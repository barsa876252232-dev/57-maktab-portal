import sqlite3
import hashlib
import hmac

import os
import json
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta

from flask_socketio import SocketIO, join_room, emit

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    jsonify,
    send_from_directory,
    abort,
    Response
)


# ==========================================
# 57BOYSUN MAKTAB PORTALI
# ==========================================

app = Flask(__name__)

# ==========================================
# SHAXMAT REYTINGI VA TURNIR BAZASI
# ==========================================

SHAXMAT_DB = "shaxmat.db"


class PostgreSQLConnection:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, query, params=None):
        query = query.replace("?", "%s")

        if query.lstrip().upper().startswith("INSERT OR IGNORE INTO"):
            query = query.replace(
                "INSERT OR IGNORE INTO",
                "INSERT INTO",
                1
            )
            query = query.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

        cursor = self.conn.cursor()
        cursor.execute(query, params or ())
        return cursor

    def commit(self):
        self.conn.commit()

    def close(self):
        self.conn.close()


def shaxmat_db():
    import psycopg2
    from psycopg2.extras import DictCursor

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL sozlanmagan.")

    database_url = database_url.replace(
        "postgres://", "postgresql://", 1
    )

    conn = psycopg2.connect(
        database_url,
        cursor_factory=DictCursor,
        connect_timeout=10
    )
    return PostgreSQLConnection(conn)


def shaxmat_bazasini_yaratish():
    conn = shaxmat_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shaxmatchilar (
            telegram_id BIGINT PRIMARY KEY,
            ism TEXT NOT NULL,
            oyinlar INTEGER DEFAULT 0,
            galaba INTEGER DEFAULT 0,
            durang INTEGER DEFAULT 0,
            maglubiyat INTEGER DEFAULT 0,
            ochko REAL DEFAULT 0
        )
    """)
    conn.commit()
    conn.close()


shaxmat_bazasini_yaratish()


# ==========================================
# SHAXMAT TURNIRLARI
# ==========================================

TURNIR_ADMIN_ID = 8074890542

def turnir_bazasini_yaratish():
    conn = shaxmat_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS shaxmat_turnirlar (
            id SERIAL PRIMARY KEY,
            nom TEXT NOT NULL,
            sana TEXT NOT NULL,
            holat TEXT DEFAULT 'Ochiq',
            yaratilgan TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS turnir_ishtirokchilari (
            turnir_id INTEGER NOT NULL,
            telegram_id BIGINT NOT NULL,
            ism TEXT NOT NULL,
            PRIMARY KEY (turnir_id, telegram_id)
        )
    """)
    conn.commit()
    conn.close()

turnir_bazasini_yaratish()



def turnir_jadval_bazasini_yaratish():
    conn = shaxmat_db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS turnir_oyinlari (
            id SERIAL PRIMARY KEY,
            turnir_id INTEGER NOT NULL,
            raund INTEGER NOT NULL,
            oq_id BIGINT NOT NULL,
            qora_id BIGINT,
            oq_ism TEXT NOT NULL,
            qora_ism TEXT NOT NULL,
            natija TEXT DEFAULT 'Kutilmoqda'
        )
    """)
    conn.commit()
    conn.close()


turnir_jadval_bazasini_yaratish()


def turnir_kuzatuv_ustunini_yaratish():
    conn = shaxmat_db()
    try:
        conn.execute("""
            ALTER TABLE turnir_oyinlari
            ADD COLUMN IF NOT EXISTS xona_kodi TEXT
        """)
        conn.commit()
    finally:
        conn.close()


turnir_kuzatuv_ustunini_yaratish()


def turnir_admin():
    return session.get("shaxmat_telegram_id") == TURNIR_ADMIN_ID


@app.route("/shaxmat/turnir/yaratish", methods=["POST"])
def turnir_yaratish():
    if not turnir_admin():
        abort(403)

    nom = request.form.get("nom", "").strip()
    sana = request.form.get("sana", "").strip()

    if nom and sana:
        conn = shaxmat_db()
        conn.execute(
            "INSERT INTO shaxmat_turnirlar (nom, sana) VALUES (?, ?)",
            (nom[:100], sana)
        )
        conn.commit()
        conn.close()

    return redirect(url_for("shaxmat_turnir"))


@app.route("/shaxmat/turnir/<int:turnir_id>/qatnashish", methods=["POST"])
def turnir_qatnashish(turnir_id):
    telegram_id = session.get("shaxmat_telegram_id")
    if not telegram_id:
        return redirect(url_for("shaxmat"))

    conn = shaxmat_db()
    turnir = conn.execute(
        "SELECT holat FROM shaxmat_turnirlar WHERE id=?",
        (turnir_id,)
    ).fetchone()
    player = conn.execute(
        "SELECT ism FROM shaxmatchilar WHERE telegram_id=?",
        (telegram_id,)
    ).fetchone()

    if turnir and turnir["holat"] == "Ochiq" and player:
        conn.execute("""
            INSERT OR IGNORE INTO turnir_ishtirokchilari
            (turnir_id, telegram_id, ism) VALUES (?, ?, ?)
        """, (turnir_id, telegram_id, player["ism"]))
        conn.commit()

    conn.close()
    return redirect(url_for("shaxmat_turnir"))


@app.route("/shaxmat/turnir/<int:turnir_id>/holat", methods=["POST"])
def turnir_holat(turnir_id):
    if not turnir_admin():
        abort(403)

    holat = request.form.get("holat")
    if holat not in ("Boshlandi", "Yakunlandi", "Ochiq"):
        abort(400)

    conn = shaxmat_db()
    conn.execute(
        "UPDATE shaxmat_turnirlar SET holat=? WHERE id=?",
        (holat, turnir_id)
    )
    conn.commit()
    conn.close()
    return redirect(url_for("shaxmat_turnir"))




# ==========================================
# TELEGRAM WEB APP AUTENTIFIKATSIYASI
# ==========================================

import urllib.parse
import time


def telegram_init_data_tekshir(init_data):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token or not init_data:
        return None

    try:
        data = dict(urllib.parse.parse_qsl(init_data))
        received_hash = data.pop("hash", None)

        if not received_hash:
            return None

        auth_date = int(data.get("auth_date", "0"))
        if abs(time.time() - auth_date) > 86400:
            return None

        check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            token.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        user = json.loads(data.get("user", "{}"))
        if not user.get("id"):
            return None

        return user

    except (ValueError, TypeError, json.JSONDecodeError):
        return None


@app.route("/api/shaxmat/login", methods=["POST"])
def shaxmat_telegram_login():
    body = request.get_json(silent=True) or {}
    user = telegram_init_data_tekshir(body.get("initData", ""))

    if not user:
        return jsonify({"success": False, "xabar": "Telegram tasdiqlanmadi."}), 401

    telegram_id = int(user["id"])
    ism = " ".join(
        str(user.get(k, "")).strip()
        for k in ("first_name", "last_name")
        if user.get(k)
    ).strip() or "O‘yinchi"

    conn = shaxmat_db()
    conn.execute("""
        INSERT INTO shaxmatchilar (telegram_id, ism)
        VALUES (?, ?)
        ON CONFLICT(telegram_id)
        DO UPDATE SET ism = excluded.ism
    """, (telegram_id, ism))
    conn.commit()
    conn.close()

    session["shaxmat_telegram_id"] = telegram_id
    return jsonify({"success": True, "ism": ism, "telegram_id": telegram_id})


app.secret_key = os.environ.get(
    "SECRET_KEY",
    "boysun57_local_development_key"
)

app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024

socketio = SocketIO(app, async_mode="threading", cors_allowed_origins=[])


# ==========================================
# SINFLAR
# ==========================================

SINF_NOMLARI = [
    "5-A", "5-B",
    "6-A", "6-B",
    "7-A",
    "8-A", "8-B",
    "9-A", "9-B",
    "10-A", "11-A"
]


# ==========================================
# MATEMATIKA TESTLARI
# ==========================================

def savol_yarat(matn, javob, tartib):
    variantlar = [
        javob - 2,
        javob - 1,
        javob + 1
    ]

    togri_joy = tartib % 4
    natija = []
    xato_index = 0

    for i in range(4):
        if i == togri_joy:
            natija.append(str(javob))
        else:
            natija.append(str(variantlar[xato_index]))
            xato_index += 1

    return {
        "savol": matn,
        "variantlar": natija,
        "javob": togri_joy
    }


def matematika_testi(sinf):
    savollar = []
    sinf = int(sinf)

    for i in range(20):
        n = i + 1

        if sinf == 5:
            tur = i % 5

            if tur == 0:
                a, b = 24 + n, 13 + n
                matn = f"Hisoblang: {a} + {b}"
                javob = a + b

            elif tur == 1:
                a, b = 70 + n, 15 + n
                matn = f"Hisoblang: {a} - {b}"
                javob = a - b

            elif tur == 2:
                a, b = 3 + n % 7, 4 + n % 5
                matn = f"Hisoblang: {a} × {b}"
                javob = a * b

            elif tur == 3:
                b = 3 + n % 7
                a = b * (2 + n % 5)
                matn = f"Hisoblang: {a} : {b}"
                javob = a // b

            else:
                a, b = 5 + n, 3 + n % 4
                matn = (
                    f"Tomonlari {a} sm va {b} sm bo‘lgan "
                    "to‘g‘ri to‘rtburchak perimetrini toping."
                )
                javob = 2 * (a + b)

        elif sinf == 6:
            tur = i % 5

            if tur == 0:
                a, b = 100 + 10*n, 10 + 10*(n % 5)
                matn = f"{a} sonining {b}% ini toping."
                javob = a * b // 100

            elif tur == 1:
                a, b = 35 + n, 17 + n
                matn = f"Hisoblang: {a} + {b}"
                javob = a + b

            elif tur == 2:
                a, b = 50 + n, 12 + n
                matn = f"Hisoblang: {a} - {b}"
                javob = a - b

            elif tur == 3:
                a, b = 4 + n % 6, 5 + n % 4
                matn = f"Hisoblang: {a} × {b}"
                javob = a * b

            else:
                a, b = 20 + n, 4
                matn = f"Hisoblang: {a} × {b}"
                javob = a * b

        elif sinf == 7:
            x = 2 + n
            a = 2 + n % 5
            b = 3 + n
            c = a * x + b
            matn = f"Tenglamani yeching: {a}x + {b} = {c}"
            javob = x

        elif sinf == 8:
            tur = i % 4

            if tur == 0:
                a = n + 3
                matn = f"Hisoblang: {a}²"
                javob = a ** 2

            elif tur == 1:
                a = n + 4
                matn = f"Hisoblang: √{a*a}"
                javob = a

            elif tur == 2:
                x = n + 2
                a = 3
                b = 5 + n
                c = a*x + b
                matn = f"Tenglamani yeching: {a}x + {b} = {c}"
                javob = x

            else:
                a = n + 2
                b = n + 3
                matn = f"Hisoblang: ({a} + {b})²"
                javob = (a + b) ** 2

        elif sinf == 9:
            x1 = 1 + n % 5
            x2 = 2 + n % 7
            b = -(x1 + x2)
            c = x1 * x2
            d = b*b - 4*c
            matn = (
                f"x² + ({b})x + {c} = 0 "
                "tenglamaning diskriminantini toping."
            )
            javob = d

        elif sinf == 10:
            a = 2 + n % 6
            b = 3 + n
            x = n + 2
            matn = f"f(x) = {a}x + {b}. f({x}) ni toping."
            javob = a*x + b

        else:
            a = 2 + n % 5
            b = 3 + n
            x = n + 1
            matn = f"f(x) = {a}x² + {b}x. f'({x}) ni toping."
            javob = 2*a*x + b

        savollar.append(
            savol_yarat(matn, javob, i)
        )

    return savollar



def fan_testi(bank):
    return [
        {
            "savol": savol,
            "variantlar": variantlar,
            "javob": togri
        }
        for savol, variantlar, togri in bank
    ]


ONA_TILI_SAVOLLARI = [
    ("Qaysi so‘z ot turkumiga kiradi?",
     ["Yugurdi", "Kitob", "Chiroyli", "Tez"], 1),

    ("Sifat nimani bildiradi?",
     ["Harakatni", "Miqdorni", "Belgini", "Shaxsni"], 2),

    ("Qaysi so‘z fe'l hisoblanadi?",
     ["O‘qidi", "Daftar", "Yashil", "Besh"], 0),

    ("Qaysi biri olmosh?",
     ["Maktab", "Chiroyli", "Yozmoq", "Men"], 3),

    ("Qaysi so‘z ravish?",
     ["Kitob", "Tez", "Oq", "O‘quvchi"], 1),

    ("Gapning birinchi so‘zi qanday harf bilan boshlanadi?",
     ["Bosh harf", "Kichik harf", "Raqam", "Belgilar bilan"], 0),

    ("Gapning bosh bo‘lagi qaysi?",
     ["Hol", "To‘ldiruvchi", "Ega", "Aniqlovchi"], 2),

    ("Kesim odatda nimani bildiradi?",
     ["Predmetni", "Eganing harakatini yoki holatini",
      "Belgini", "Joyni"], 1),

    ("Go‘zal so‘zining sinonimini toping.",
     ["Yomon", "Katta", "Uzoq", "Chiroyli"], 3),

    ("Baland so‘zining antonimini toping.",
     ["Past", "Uzun", "Keng", "Yuqori"], 0),

    ("Qaysi so‘z ko‘p ma'noli bo‘lishi mumkin?",
     ["Daraxt", "Qalam", "Bosh", "Deraza"], 2),

    ("Qaysi biri undosh tovush?",
     ["A", "B", "O", "E"], 1),

    ("Qaysi biri unli tovush?",
     ["A", "B", "D", "K"], 0),

    ("Kitob so‘zi nechta bo‘g‘indan iborat?",
     ["1", "3", "2", "4"], 2),

    ("Qaysi qo‘shimcha so‘z yasovchi?",
     ["-lar", "-ni", "-da", "-chi"], 3),

    ("Qaysi biri qo‘shma so‘z?",
     ["Gulzor", "Temiryo‘l", "Kitoblar", "Bolalar"], 1),

    ("Darak gap oxiriga qaysi tinish belgisi qo‘yiladi?",
     [".", "?", "!", ","], 0),

    ("Undov gap oxiriga qaysi belgi qo‘yiladi?",
     [".", ",", "!", ":"], 2),

    ("Qaratqich kelishigi qo‘shimchasi qaysi?",
     ["-ni", "-ga", "-dan", "-ning"], 3),

    ("Tushum kelishigi qo‘shimchasi qaysi?",
     ["-ning", "-ni", "-ga", "-da"], 1)
]


ADABIYOT_SAVOLLARI = [
    ("Alisher Navoiy qaysi mashhur asarlar turkumini yaratgan?",
     ["Boburnoma", "O‘tkan kunlar", "Xamsa", "Shum bola"], 2),

    ("Boburning mashhur memuar asari qaysi?",
     ["Boburnoma", "Navoiy", "Mehrobdan chayon", "Kecha va kunduz"], 0),

    ("O‘tkan kunlar romanining muallifi kim?",
     ["Cho‘lpon", "Abdulla Qodiriy", "Oybek", "G‘afur G‘ulom"], 1),

    ("Kecha va kunduz romanini kim yozgan?",
     ["Oybek", "Hamza", "Abdulla Oripov", "Cho‘lpon"], 3),

    ("Navoiy tarixiy romanining muallifi kim?",
     ["Oybek", "Bobur", "Cho‘lpon", "Hamza"], 0),

    ("Shum bola asarining muallifi kim?",
     ["Abdulla Qahhor", "Oybek", "G‘afur G‘ulom", "Cho‘lpon"], 2),

    ("O‘zbegim qasidasining muallifi kim?",
     ["Erkin Vohidov", "Abdulla Oripov", "Oybek", "Bobur"], 0),

    ("O‘zbekiston she'rining muallifi kim?",
     ["Cho‘lpon", "Hamza", "Navoiy", "Abdulla Oripov"], 3),

    ("Maqol qaysi ijod turiga mansub?",
     ["Xalq og‘zaki ijodi", "Ilmiy asar", "Drama", "Roman"], 0),

    ("Masallarda ko‘pincha qaysi obrazlardan foydalaniladi?",
     ["Faqat tarixiy shaxslar", "Faqat bolalar",
      "Hayvonlar", "Faqat olimlar"], 2),

    ("Ruboiy necha misradan iborat?",
     ["2", "4", "6", "8"], 1),

    ("G‘azal qanday janr?",
     ["Drama", "Roman", "Hikoya", "Lirik she'riy janr"], 3),

    ("Doston qanday asar?",
     ["Yirik she'riy asar", "Lug‘at", "Maqola", "Xat"], 0),

    ("Maqolning asosiy xususiyati nima?",
     ["Faqat kulgi", "Faqat tasvir",
      "Qisqa va hikmatli fikr", "Faqat savol"], 2),

    ("Ertaklarda ko‘pincha qanday voqealar uchraydi?",
     ["Faqat ilmiy tajribalar", "Sehrli va xayoliy voqealar",
      "Faqat yangiliklar", "Faqat qonunlar"], 1),

    ("Drama asari asosan qayerda namoyish etiladi?",
     ["Kutubxonada", "Muzeyda", "Laboratoriyada", "Sahnada"], 3),

    ("Hikoya qanday janr?",
     ["Kichik nasriy asar", "Lirik she'r", "Doston", "Qasida"], 0),

    ("Roman qanday janr?",
     ["Maqol", "Topishmoq", "Yirik nasriy asar", "Ruboiy"], 2),

    ("Zaharli hayot asarining muallifi kim?",
     ["Oybek", "Hamza Hakimzoda Niyoziy",
      "Bobur", "Abdulla Oripov"], 1),

    ("Alpomish qanday asar?",
     ["Roman", "Hikoya", "Drama", "Xalq dostoni"], 3)
]


TESTLAR = {}

for sinf in SINF_NOMLARI:
    raqam = sinf.split("-")[0]

    TESTLAR[sinf] = {
        "Matematika": matematika_testi(raqam),
        "Ona tili": fan_testi(ONA_TILI_SAVOLLARI),
        "Adabiyot": fan_testi(ADABIYOT_SAVOLLARI)
    }


# ==========================================
# BOSH SAHIFA
# ==========================================

@app.route("/")
def bosh_sahifa():
    return render_template("index.html")


# ==========================================
# MAKTAB HAQIDA
# ==========================================

@app.route("/haqida")
def maktab_haqida():
    return render_template("haqida.html")


# ==========================================
# YANGILIKLAR
# ==========================================

NEWS_BOT_API = os.environ.get(
    "BOT_API_URL",
    "https://five7-maktab-bot-1.onrender.com"
).rstrip("/")
NEWS_API_SECRET = os.environ.get("NEWS_API_SECRET", "")


@app.route("/yangiliklar")
def yangiliklar():
    posts = []
    news_error = None

    if not NEWS_API_SECRET:
        news_error = "Yangiliklar xizmati hali sozlanmagan."
    else:
        try:
            req = urllib.request.Request(
                NEWS_BOT_API + "/api/portal/news?limit=50",
                headers={"X-News-Secret": NEWS_API_SECRET}
            )
            with urllib.request.urlopen(req, timeout=40) as response:
                data = json.loads(response.read().decode("utf-8"))

            posts = data.get("posts", [])

            for post in posts:
                sana = datetime.fromtimestamp(
                    int(post["post_date"]),
                    timezone.utc
                ).astimezone(timezone(timedelta(hours=5)))
                post["date_label"] = sana.strftime("%d.%m.%Y — %H:%M")
                post["media_url"] = (
                    url_for("yangilik_media", message_id=post["message_id"])
                    if post.get("media_type") else None
                )

        except Exception:
            app.logger.exception("Telegram yangiliklarini olishda xato")
            news_error = "Yangiliklarni yuklashda vaqtinchalik xatolik yuz berdi."

    return render_template(
        "yangiliklar.html",
        posts=posts,
        news_error=news_error
    )


@app.route("/yangiliklar/media/<int:message_id>")
def yangilik_media(message_id):
    if not NEWS_API_SECRET:
        abort(503)

    try:
        req = urllib.request.Request(
            NEWS_BOT_API + f"/api/portal/media/{message_id}",
            headers={"X-News-Secret": NEWS_API_SECRET}
        )
        with urllib.request.urlopen(req, timeout=60) as response:
            content = response.read()
            content_type = response.headers.get_content_type()

        return Response(
            content,
            content_type=content_type,
            headers={"Cache-Control": "public, max-age=300"}
        )

    except urllib.error.HTTPError as error:
        abort(error.code if 400 <= error.code <= 599 else 502)
    except Exception:
        app.logger.exception("Yangilik media faylini olishda xato")
        abort(502)


# ==========================================
# BOG'LANISH
# ==========================================

@app.route("/boglanish")
def boglanish():
    return render_template("boglanish.html")


# ==========================================
# ONLINE TESTLAR
# ==========================================

@app.route("/testlar")
def testlar():
    return render_template(
        "testlar.html",
        mode="sinflar",
        sinflar=SINF_NOMLARI
    )


@app.route("/testlar/<sinf>")
def fan_tanlash(sinf):
    if sinf not in SINF_NOMLARI:
        return redirect(url_for("testlar"))

    fanlar = list(TESTLAR[sinf].keys())

    return render_template(
        "testlar.html",
        mode="fanlar",
        sinf=sinf,
        fanlar=fanlar
    )


@app.route(
    "/test/<sinf>/<fan>",
    methods=["GET", "POST"]
)
def test_ishlash(sinf, fan):
    if sinf not in TESTLAR or fan not in TESTLAR[sinf]:
        return redirect(url_for("testlar"))

    savollar = TESTLAR[sinf][fan]

    if request.method == "POST":
        togri = 0
        javoblar = []

        for i, savol in enumerate(savollar):
            tanlov = request.form.get(f"savol_{i}")
            to_gri_javob = str(savol["javob"])

            if tanlov == to_gri_javob:
                togri += 1

            javoblar.append({
                "savol": savol["savol"],
                "togri": tanlov == to_gri_javob
            })

        jami = len(savollar)
        foiz = round(togri / jami * 100) if jami else 0

        return render_template(
            "testlar.html",
            mode="natija",
            sinf=sinf,
            fan=fan,
            togri=togri,
            jami=jami,
            foiz=foiz,
            javoblar=javoblar
        )

    return render_template(
        "testlar.html",
        mode="test",
        sinf=sinf,
        fan=fan,
        savollar=savollar
    )


# ==========================================
# AI YORDAMCHI SAHIFASI
# ==========================================

@app.route("/ai")
def ai_yordamchi():
    return render_template("ai.html")


# ==========================================
# GEMINI AI API
# ==========================================

@app.route("/api/ai", methods=["POST"])
def ai_javob():

    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        return jsonify({
            "error": "Gemini API kaliti sozlanmagan."
        }), 503

    data = request.get_json(silent=True) or {}
    savol = str(data.get("message", "")).strip()

    if not savol:
        return jsonify({
            "error": "Iltimos, savolingizni yozing."
        }), 400

    if len(savol) > 2000:
        return jsonify({
            "error": "Savol 2000 belgidan oshmasligi kerak."
        }), 400

    tarix = session.get("ai_history", [])

    tarix.append({
        "role": "user",
        "parts": [{"text": savol}]
    })

    tarix = tarix[-12:]

    payload = {
        "systemInstruction": {
            "parts": [{
                "text": (
                    "Sen 57BOYSUN maktab portalining AI yordamchisisan. "
                    "O'quvchilar va o'qituvchilarga o'zbek tilida "
                    "tushunarli, odobli va foydali javob ber. "
                    "Matematika, fanlar, IT va umumiy bilimlarda "
                    "yordam ber. Savollarga imkon qadar aniq javob ber. "
                    "Bilmagan ma'lumotingni to'qib chiqarmagin."
                )
            }]
        },
        "contents": tarix,
        "generationConfig": {
            "temperature": 0.7,
            "maxOutputTokens": 1024
        }
    }

    model = os.environ.get(
        "GEMINI_MODEL",
        "gemini-flash-lite-latest"
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + model
        + ":generateContent"
    )

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=35) as response:
            natija = json.loads(
                response.read().decode("utf-8")
            )

        candidates = natija.get("candidates", [])

        if not candidates:
            return jsonify({
                "error": "AI hozir javob bera olmadi. Qayta urinib ko'ring."
            }), 502

        javob = (
            candidates[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )

        if not javob:
            return jsonify({
                "error": "AI bo'sh javob qaytardi."
            }), 502

        tarix.append({
            "role": "model",
            "parts": [{"text": javob}]
        })

        session["ai_history"] = tarix[-12:]

        return jsonify({
            "reply": javob
        })

    except urllib.error.HTTPError as e:
        xabar = e.read().decode(
            "utf-8",
            errors="replace"
        )

        print(
            "GEMINI HTTP XATOSI:",
            e.code,
            xabar,
            flush=True
        )

        if e.code == 429:
            return jsonify({
                "error": "AI so'rovlar limiti vaqtincha tugadi. Keyinroq urinib ko'ring."
            }), 429

        return jsonify({
            "error": "Gemini xizmatida xatolik yuz berdi."
        }), 502

    except urllib.error.URLError as e:
        print(
            "GEMINI ULANISH XATOSI:",
            repr(e),
            flush=True
        )

        return jsonify({
            "error": "Internet yoki Gemini serveriga ulanishda muammo."
        }), 504

    except Exception as e:
        print(
            "GEMINI XATOSI:",
            repr(e),
            flush=True
        )

        return jsonify({
            "error": "AI javobini olishda xatolik yuz berdi."
        }), 500


# ==========================================
# AI SUHBAT TARIXINI TOZALASH
# ==========================================

@app.route("/api/ai/clear", methods=["POST"])
def ai_tarixni_tozalash():
    session.pop("ai_history", None)

    return jsonify({
        "ok": True,
        "message": "Suhbat tarixi tozalandi."
    })
# ================= ELEKTRON KUTUBXONA =================

@app.route("/kutubxona")
def kutubxona():
    return render_template("kutubxona.html")


@app.route("/kutubxona/<int:sinf>")
def kutubxona_sinf(sinf):
    if sinf < 5 or sinf > 11:
        abort(404)

    papka = Path(app.root_path) / "static" / "darsliklar" / f"{sinf}-sinf"
    papka.mkdir(parents=True, exist_ok=True)

    pdf_fayllar = sorted(
        fayl.name for fayl in papka.iterdir()
        if fayl.is_file() and fayl.suffix.lower() == ".pdf"
    )

    return render_template(
        "kutubxona_sinf.html",
        sinf=sinf,
        pdf_fayllar=pdf_fayllar
    )


@app.route("/kutubxona-pdf/<int:sinf>/<path:fayl>")
def kutubxona_pdf(sinf, fayl):
    if sinf < 5 or sinf > 11 or Path(fayl).name != fayl:
        abort(404)

    papka = Path(app.root_path) / "static" / "darsliklar" / f"{sinf}-sinf"

    return send_from_directory(
        papka,
        fayl,
        as_attachment=True
    )


# ==========================================
# XATOLIK SAHIFALARI
# ==========================================

@app.errorhandler(404)
def sahifa_topilmadi(error):
    return "Sahifa topilmadi (404)", 404


@app.errorhandler(413)
def fayl_hajmi_xatosi(error):
    return jsonify({
        "error": "So'rov hajmi juda katta."
    }), 413


# ==========================================
# SHAXMAT SAHIFASI
# ==========================================


# ==========================================
# SHAXMAT TURNIR JADVALI
# ==========================================



@app.route("/shaxmat/turnir")
def shaxmat_turnir():
    conn = shaxmat_db()

    reyting = conn.execute("""
        SELECT ism, oyinlar, galaba, durang, maglubiyat, ochko
        FROM shaxmatchilar
        ORDER BY ochko DESC, galaba DESC, ism ASC
    """).fetchall()

    turnir_rows = conn.execute("""
        SELECT t.id, t.nom, t.sana, t.holat,
               COUNT(i.telegram_id) AS qatnashchilar
        FROM shaxmat_turnirlar t
        LEFT JOIN turnir_ishtirokchilari i ON i.turnir_id=t.id
        GROUP BY t.id
        ORDER BY t.id DESC
    """).fetchall()

    turnirlar = []

    for t in turnir_rows:
        tid = t["id"]

        participants = conn.execute("""
            SELECT telegram_id, ism
            FROM turnir_ishtirokchilari
            WHERE turnir_id=?
            ORDER BY LOWER(ism)
        """, (tid,)).fetchall()

        games = conn.execute("""
            SELECT * FROM turnir_oyinlari
            WHERE turnir_id=?
            ORDER BY raund, id
        """, (tid,)).fetchall()

        scores = {}
        for player in participants:
            scores[player["telegram_id"]] = {
                "ism": player["ism"],
                "ochko": 0.0,
                "galaba": 0
            }

        rounds = {}
        for game in games:
            r = game["raund"]
            rounds.setdefault(r, []).append(game)

            result = game["natija"]
            oq = game["oq_id"]
            qora = game["qora_id"]

            if result == "1-0" and oq in scores:
                scores[oq]["ochko"] += 1
                scores[oq]["galaba"] += 1
            elif result == "0-1" and qora in scores:
                scores[qora]["ochko"] += 1
                scores[qora]["galaba"] += 1
            elif result == "1/2-1/2":
                if oq in scores:
                    scores[oq]["ochko"] += 0.5
                if qora in scores:
                    scores[qora]["ochko"] += 0.5

        jadval = sorted(
            scores.values(),
            key=lambda x: (-x["ochko"], -x["galaba"], x["ism"])
        )

        turnirlar.append({
            "id": tid,
            "nom": t["nom"],
            "sana": t["sana"],
            "holat": t["holat"],
            "qatnashchilar": t["qatnashchilar"],
            "ishtirokchilar": participants,
            "rounds": rounds,
            "jadval": jadval,
            "juftlik_yaratilgan": len(games) > 0
        })

    telegram_id = session.get("shaxmat_telegram_id")
    admin = turnir_admin()
    conn.close()

    return render_template(
        "shaxmat_turnir.html",
        reyting=reyting,
        turnirlar=turnirlar,
        admin=admin,
        telegram_id=telegram_id
    )


@app.route("/shaxmat/turnir/<int:turnir_id>/juftlik-yaratish", methods=["POST"])
def turnir_juftlik_yaratish(turnir_id):
    if not turnir_admin():
        abort(403)

    conn = shaxmat_db()

    turnir = conn.execute(
        "SELECT holat FROM shaxmat_turnirlar WHERE id=?",
        (turnir_id,)
    ).fetchone()

    if not turnir or turnir["holat"] != "Boshlandi":
        conn.close()
        abort(400)

    mavjud = conn.execute(
        "SELECT COUNT(*) FROM turnir_oyinlari WHERE turnir_id=?",
        (turnir_id,)
    ).fetchone()[0]

    if mavjud:
        conn.close()
        return redirect(url_for("shaxmat_turnir"))

    players = conn.execute("""
        SELECT telegram_id, ism
        FROM turnir_ishtirokchilari
        WHERE turnir_id=?
        ORDER BY LOWER(ism)
    """, (turnir_id,)).fetchall()

    if len(players) < 2:
        conn.close()
        return redirect(url_for("shaxmat_turnir"))

    # Aylana tizimida barcha ishtirokchilar o'zaro o'ynaydi.
    rotation = list(players)

    if len(rotation) % 2:
        rotation.append(None)

    total = len(rotation)
    rounds_count = total - 1

    for round_no in range(1, rounds_count + 1):
        for i in range(total // 2):
            a = rotation[i]
            b = rotation[total - 1 - i]

            if a is None and b is None:
                continue

            if a is None:
                conn.execute("""
                    INSERT INTO turnir_oyinlari
                    (turnir_id, raund, oq_id, qora_id,
                     oq_ism, qora_ism, natija)
                    VALUES (?, ?, ?, NULL, ?, 'Dam olish', '1-0')
                """, (
                    turnir_id, round_no,
                    b["telegram_id"], b["ism"]
                ))
                continue

            if b is None:
                conn.execute("""
                    INSERT INTO turnir_oyinlari
                    (turnir_id, raund, oq_id, qora_id,
                     oq_ism, qora_ism, natija)
                    VALUES (?, ?, ?, NULL, ?, 'Dam olish', '1-0')
                """, (
                    turnir_id, round_no,
                    a["telegram_id"], a["ism"]
                ))
                continue

            # Ranglarni raundlar bo'yicha almashtirish.
            oq, qora = (a, b) if round_no % 2 else (b, a)

            conn.execute("""
                INSERT INTO turnir_oyinlari
                (turnir_id, raund, oq_id, qora_id, oq_ism, qora_ism)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                turnir_id, round_no,
                oq["telegram_id"], qora["telegram_id"],
                oq["ism"], qora["ism"]
            ))

        # Birinchi o'yinchi joyida qoladi, qolganlar aylanadi.
        rotation = [rotation[0]] + [rotation[-1]] + rotation[1:-1]

    conn.commit()
    conn.close()
    return redirect(url_for("shaxmat_turnir"))


@app.route(
    "/shaxmat/turnir/<int:turnir_id>/natija/<int:oyin_id>",
    methods=["POST"]
)
def turnir_natija_kiritish(turnir_id, oyin_id):
    if not turnir_admin():
        abort(403)

    natija = request.form.get("natija")
    if natija not in ("1-0", "0-1", "1/2-1/2"):
        abort(400)

    conn = shaxmat_db()

    conn.execute("""
        UPDATE turnir_oyinlari
        SET natija=?
        WHERE id=? AND turnir_id=? AND qora_id IS NOT NULL
    """, (natija, oyin_id, turnir_id))

    conn.commit()
    conn.close()

    return redirect(url_for("shaxmat_turnir"))


@app.route("/shaxmat")
def shaxmat():
    return render_template("shaxmat.html")

# ==========================================
# ONLAYN SHAXMAT — 1v1 XONALAR
# ==========================================

import random
import string
import chess
from threading import RLock

shaxmat_xonalari = {}
shaxmat_lock = RLock()
shaxmat_qidiruv_navbati = []
shaxmat_foydalanuvchilar = {}


@socketio.on("connect")
def shaxmat_socket_ulan():
    telegram_id = session.get("shaxmat_telegram_id")
    shaxmat_foydalanuvchilar[request.sid] = int(telegram_id) if telegram_id else None


def shaxmat_natijasini_saqlash(xona, natija):
    if xona.get("scored"):
        return

    xona["scored"] = True
    oq = xona.get("users", {}).get("white")
    qora = xona.get("users", {}).get("black")

    if not oq or not qora or oq == qora:
        return

    conn = shaxmat_db()
    try:
        if natija == "1-0":
            natijalar = [(oq, 1, 0, 0, 1), (qora, 0, 0, 1, 0)]
        elif natija == "0-1":
            natijalar = [(oq, 0, 0, 1, 0), (qora, 1, 0, 0, 1)]
        else:
            natijalar = [(oq, 0, 1, 0, 0.5), (qora, 0, 1, 0, 0.5)]

        for uid, galaba, durang, maglubiyat, ochko in natijalar:
            conn.execute("""
                UPDATE shaxmatchilar
                SET oyinlar = oyinlar + 1,
                    galaba = galaba + ?,
                    durang = durang + ?,
                    maglubiyat = maglubiyat + ?,
                    ochko = ochko + ?
                WHERE telegram_id = ?
            """, (galaba, durang, maglubiyat, ochko, uid))

        conn.commit()
    finally:
        conn.close()


def yangi_xona_kodi():
    while True:
        kod = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        if kod not in shaxmat_xonalari:
            return kod


@socketio.on("xona_yaratish")
def xona_yaratish():
    user_id = shaxmat_foydalanuvchilar.get(request.sid)
    if not user_id:
        emit("shaxmat_xatosi", {"xabar": "Avval Telegram orqali kiring."})
        return

    with shaxmat_lock:
        kod = yangi_xona_kodi()
        shaxmat_xonalari[kod] = {
            "board": chess.Board(),
            "players": {},
            "sids": {},
            "users": {"white": user_id},
            "scored": False
        }
        join_room(kod)
        shaxmat_xonalari[kod]["players"][request.sid] = "white"
        shaxmat_xonalari[kod]["sids"]["white"] = request.sid

    emit("xona_yaratildi", {"kod": kod, "rang": "white"})


@socketio.on("xonaga_qoshilish")
def xonaga_qoshilish(data):
    kod = str((data or {}).get("kod", "")).strip().upper()
    user_id = shaxmat_foydalanuvchilar.get(request.sid)
    if not user_id:
        emit("shaxmat_xatosi", {"xabar": "Avval Telegram orqali kiring."})
        return

    with shaxmat_lock:
        xona = shaxmat_xonalari.get(kod)

        if not xona:
            emit("shaxmat_xatosi", {"xabar": "Bunday xona topilmadi."})
            return

        if len(xona["players"]) >= 2:
            emit("shaxmat_xatosi", {"xabar": "Xona to‘la."})
            return

        if request.sid in xona["players"]:
            emit("shaxmat_xatosi", {"xabar": "Siz bu xonaga allaqachon kirgansiz."})
            return

        if user_id in xona.get("users", {}).values():
            emit("shaxmat_xatosi", {"xabar": "Bir akkaunt bilan ikki tomonda o‘ynab bo‘lmaydi."})
            return

        join_room(kod)
        xona["players"][request.sid] = "black"
        xona["sids"]["black"] = request.sid
        xona.setdefault("users", {})["black"] = user_id
        fen = xona["board"].fen()

    emit("xonaga_kirdingiz", {"kod": kod, "rang": "black", "fen": fen})
    emit("raqib_kirdi", {"xabar": "Raqib xonaga qo‘shildi."}, to=kod, include_self=False)




@socketio.on("raqib_qidirish")
def raqib_qidirish():
    sid = request.sid
    user_id = shaxmat_foydalanuvchilar.get(sid)
    if not user_id:
        emit("shaxmat_xatosi", {"xabar": "Avval Telegram orqali kiring."})
        return

    with shaxmat_lock:
        if sid in shaxmat_qidiruv_navbati:
            emit("qidiruv_boshlandi", {"xabar": "Raqib qidirilmoqda..."})
            return

        shaxmat_qidiruv_navbati.append(sid)

        if len(shaxmat_qidiruv_navbati) < 2:
            emit("qidiruv_boshlandi", {"xabar": "Raqib qidirilmoqda..."})
            return

        oq_sid = shaxmat_qidiruv_navbati.pop(0)
        qora_sid = shaxmat_qidiruv_navbati.pop(0)

        kod = yangi_xona_kodi()
        board = chess.Board()

        shaxmat_xonalari[kod] = {
            "board": board,
            "players": {
                oq_sid: "white",
                qora_sid: "black"
            },
            "sids": {
                "white": oq_sid,
                "black": qora_sid
            },
            "users": {
                "white": shaxmat_foydalanuvchilar.get(oq_sid),
                "black": shaxmat_foydalanuvchilar.get(qora_sid)
            },
            "scored": False
        }

        join_room(kod, sid=oq_sid)
        join_room(kod, sid=qora_sid)

        fen = board.fen()

    socketio.emit("xonaga_kirdingiz", {
        "kod": kod,
        "rang": "white",
        "fen": fen
    }, to=oq_sid)

    socketio.emit("xonaga_kirdingiz", {
        "kod": kod,
        "rang": "black",
        "fen": fen
    }, to=qora_sid)

    socketio.emit("raqib_kirdi", {
        "xabar": "Raqib topildi! O‘yin boshlandi."
    }, to=oq_sid)

    socketio.emit("raqib_kirdi", {
        "xabar": "Raqib topildi! O‘yin boshlandi."
    }, to=qora_sid)


@socketio.on("qidirishni_bekor_qilish")
def qidirishni_bekor_qilish():
    sid = request.sid

    with shaxmat_lock:
        if sid in shaxmat_qidiruv_navbati:
            shaxmat_qidiruv_navbati.remove(sid)

    emit("qidiruv_bekor_qilindi", {
        "xabar": "Raqib qidirish bekor qilindi."
    })


@socketio.on("shaxmat_yurish")
def shaxmat_yurish(data):
    data = data or {}
    kod = str(data.get("kod", "")).strip().upper()
    uci = str(data.get("yurish", "")).strip()

    with shaxmat_lock:
        xona = shaxmat_xonalari.get(kod)

        if not xona or request.sid not in xona["players"]:
            emit("shaxmat_xatosi", {"xabar": "Siz bu xona ishtirokchisi emassiz."})
            return

        rang = xona["players"][request.sid]
        board = xona["board"]

        if (rang == "white") != board.turn:
            emit("shaxmat_xatosi", {"xabar": "Hozir sizning navbatingiz emas."})
            return

        try:
            yurish = chess.Move.from_uci(uci)
        except ValueError:
            emit("shaxmat_xatosi", {"xabar": "Yurish formati noto‘g‘ri."})
            return

        if yurish not in board.legal_moves:
            emit("shaxmat_xatosi", {"xabar": "Bu yurish mumkin emas."})
            return

        board.push(yurish)
        fen = board.fen()
        tugadi = board.is_game_over()
        natija = board.result() if tugadi else None

        if tugadi:
            shaxmat_natijasini_saqlash(xona, natija)
            if xona.get("turnir_oyin_id"):
                conn = shaxmat_db()
                try:
                    conn.execute("""
                        UPDATE turnir_oyinlari
                        SET natija=?
                        WHERE id=? AND natija='Kutilmoqda'
                    """, (natija, xona["turnir_oyin_id"]))
                    conn.commit()
                finally:
                    conn.close()

    emit("raqib_yurdi", {
        "fen": fen,
        "tugadi": tugadi,
        "natija": natija
    }, to=kod, include_self=False)



@socketio.on("turnir_oyiniga_qoshilish")
def turnir_oyiniga_qoshilish(data):
    data = data or {}
    oyin_id = data.get("oyin_id")
    user_id = shaxmat_foydalanuvchilar.get(request.sid)

    if not user_id:
        emit("shaxmat_xatosi", {"xabar": "O'yinchi akkauntiga kiring."})
        return

    conn = shaxmat_db()
    game = conn.execute("""
        SELECT id, turnir_id, oq_id, qora_id, oq_ism, qora_ism,
               natija, xona_kodi
        FROM turnir_oyinlari WHERE id=?
    """, (oyin_id,)).fetchone()

    if not game or user_id not in (game["oq_id"], game["qora_id"]):
        conn.close()
        emit("shaxmat_xatosi", {"xabar": "Siz bu o'yin ishtirokchisi emassiz."})
        return

    if game["natija"] != "Kutilmoqda":
        conn.close()
        emit("shaxmat_xatosi", {"xabar": "Bu o'yin yakunlangan."})
        return

    with shaxmat_lock:
        kod = game["xona_kodi"]

        if not kod:
            kod = yangi_xona_kodi()
            conn.execute(
                "UPDATE turnir_oyinlari SET xona_kodi=? WHERE id=?",
                (kod, oyin_id)
            )
            conn.commit()

            shaxmat_xonalari[kod] = {
                "board": chess.Board(),
                "players": {},
                "sids": {},
                "users": {},
                "scored": False,
                "turnir_oyin_id": oyin_id,
                "turnir_id": game["turnir_id"]
            }

        xona = shaxmat_xonalari.get(kod)

        if not xona:
            conn.close()
            emit("shaxmat_xatosi", {
                "xabar": "O'yin xonasi server qayta ishga tushgani sababli mavjud emas. Admin bilan bog'laning."
            })
            return

        rang = "white" if user_id == game["oq_id"] else "black"

        if rang in xona["sids"] and xona["sids"][rang] != request.sid:
            conn.close()
            emit("shaxmat_xatosi", {"xabar": "Bu o'yinchi boshqa qurilmada ulangan."})
            return

        join_room(kod)
        xona["players"][request.sid] = rang
        xona["sids"][rang] = request.sid
        xona["users"][rang] = user_id

        fen = xona["board"].fen()

    conn.close()

    emit("turnir_xonaga_kirdingiz", {
        "kod": kod,
        "rang": rang,
        "fen": fen,
        "oq": game["oq_ism"],
        "qora": game["qora_ism"]
    })

    if len(xona["players"]) == 2:
        emit("raqib_kirdi", {"xabar": "Ikkala o'yinchi ham tayyor."}, to=kod)


@socketio.on("turnir_tomosha_qilish")
def turnir_tomosha_qilish(data):
    data = data or {}
    oyin_id = data.get("oyin_id")

    conn = shaxmat_db()
    game = conn.execute("""
        SELECT id, oq_ism, qora_ism, natija, xona_kodi
        FROM turnir_oyinlari WHERE id=?
    """, (oyin_id,)).fetchone()
    conn.close()

    if not game or not game["xona_kodi"]:
        emit("shaxmat_xatosi", {"xabar": "O'yin hali boshlanmagan."})
        return

    kod = game["xona_kodi"]

    with shaxmat_lock:
        xona = shaxmat_xonalari.get(kod)
        if not xona:
            emit("shaxmat_xatosi", {"xabar": "Jonli o'yin xonasi topilmadi."})
            return

        join_room(kod)
        fen = xona["board"].fen()

    emit("kuzatuv_yangilanish", {
        "fen": fen,
        "oq": game["oq_ism"],
        "qora": game["qora_ism"],
        "natija": game["natija"]
    })


@socketio.on("disconnect")
def shaxmat_uzildi(reason=None):
    with shaxmat_lock:
        if request.sid in shaxmat_qidiruv_navbati:
            shaxmat_qidiruv_navbati.remove(request.sid)

        shaxmat_foydalanuvchilar.pop(request.sid, None)

        for kod, xona in list(shaxmat_xonalari.items()):
            if request.sid in xona["players"]:
                rang = xona["players"].pop(request.sid)
                xona["sids"].pop(rang, None)
                if not xona["players"]:
                    shaxmat_xonalari.pop(kod, None)
                else:
                    emit("raqib_uzildi", {"xabar": "Raqib aloqasi uzildi."}, to=kod)
                break


# ==========================================
# SHAXMAT SERVERI
# ==========================================

# ==========================================
# SEO: ROBOTS.TXT VA SITEMAP.XML
# ==========================================

@app.route("/robots.txt")
def robots_txt():
    from flask import make_response
    content = """User-agent: *
Allow: /

Sitemap: https://five7-maktab-portal.onrender.com/sitemap.xml
"""
    response = make_response(content)
    response.headers["Content-Type"] = "text/plain; charset=utf-8"
    return response


@app.route("/sitemap.xml")
def sitemap_xml():
    from flask import make_response
    from datetime import date

    urls = [
        "/", "/haqida", "/yangiliklar", "/boglanish",
        "/testlar", "/ai", "/kutubxona", "/shaxmat"
    ]

    today = date.today().isoformat()
    xml = ['<?xml version="1.0" encoding="UTF-8"?>']
    xml.append('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">')

    for path in urls:
        xml.append(
            "<url>"
            f"<loc>https://five7-maktab-portal.onrender.com{path}</loc>"
            f"<lastmod>{today}</lastmod>"
            "<changefreq>weekly</changefreq>"
            "<priority>0.8</priority>"
            "</url>"
        )

    xml.append("</urlset>")
    response = make_response("\n".join(xml))
    response.headers["Content-Type"] = "application/xml; charset=utf-8"
    return response

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000, debug=False)


# ==========================================
# 57BOYSUN AFC ELITE TURNIR TIZIMI
# ==========================================

from afc_elite.db import (
    afc_turnir_yaratish,
    afc_keyingi_turni_yaratish,
    afc_jadval
)


@app.route("/shaxmat/afc/yaratish", methods=["POST"])
def afc_yaratish():
    if not turnir_admin():
        abort(403)

    nom = request.form.get("nom", "").strip()
    sana = request.form.get("sana", "").strip()

    if not nom or not sana:
        abort(400)

    conn = shaxmat_db()
    afc_turnir_yaratish(conn, nom, sana)
    conn.close()

    return redirect(url_for("shaxmat_turnir"))


@app.route("/shaxmat/afc/<int:turnir_id>/qatnashish", methods=["POST"])
def afc_qatnashish(turnir_id):
    telegram_id = session.get("shaxmat_telegram_id")

    if not telegram_id:
        abort(403)

    conn = shaxmat_db()

    turnir = conn.execute("""
        SELECT holat, turnir_turi
        FROM shaxmat_turnirlar
        WHERE id=?
    """, (turnir_id,)).fetchone()

    if not turnir or turnir["turnir_turi"] != "afc_elite":
        conn.close()
        abort(404)

    if turnir["holat"] != "Ochiq":
        conn.close()
        abort(400)

    player = conn.execute("""
        SELECT ism FROM shaxmatchilar
        WHERE telegram_id=?
    """, (telegram_id,)).fetchone()

    if not player:
        conn.close()
        abort(400)

    count = conn.execute("""
        SELECT COUNT(*) AS son
        FROM turnir_ishtirokchilari
        WHERE turnir_id=?
    """, (turnir_id,)).fetchone()["son"]

    exists = conn.execute("""
        SELECT telegram_id
        FROM turnir_ishtirokchilari
        WHERE turnir_id=? AND telegram_id=?
    """, (turnir_id, telegram_id)).fetchone()

    if not exists:
        if count >= 32:
            conn.close()
            abort(400)

        conn.execute("""
            INSERT INTO turnir_ishtirokchilari
            (turnir_id, telegram_id, ism)
            VALUES (?, ?, ?)
        """, (turnir_id, telegram_id, player["ism"]))

    conn.commit()
    conn.close()

    return redirect(url_for("shaxmat_turnir"))


@app.route("/shaxmat/afc/<int:turnir_id>/boshlash", methods=["POST"])
def afc_boshlash(turnir_id):
    if not turnir_admin():
        abort(403)

    conn = shaxmat_db()

    count = conn.execute("""
        SELECT COUNT(*) AS son
        FROM turnir_ishtirokchilari
        WHERE turnir_id=?
    """, (turnir_id,)).fetchone()["son"]

    turnir = conn.execute("""
        SELECT holat, turnir_turi
        FROM shaxmat_turnirlar
        WHERE id=?
    """, (turnir_id,)).fetchone()

    if not turnir or turnir["turnir_turi"] != "afc_elite":
        conn.close()
        abort(404)

    if turnir["holat"] != "Ochiq" or count != 32:
        conn.close()
        abort(400)

    conn.execute("""
        UPDATE shaxmat_turnirlar
        SET holat='Boshlandi'
        WHERE id=?
    """, (turnir_id,))

    conn.commit()
    conn.close()

    return redirect(url_for("shaxmat_turnir"))


@app.route("/shaxmat/afc/<int:turnir_id>/keyingi-tur", methods=["POST"])
def afc_keyingi_tur(turnir_id):
    if not turnir_admin():
        abort(403)

    conn = shaxmat_db()

    try:
        afc_keyingi_turni_yaratish(conn, turnir_id)
    except ValueError as e:
        conn.close()
        return str(e), 400

    conn.close()
    return redirect(url_for("shaxmat_turnir"))


@app.route(
    "/shaxmat/afc/<int:turnir_id>/natija/<int:oyin_id>",
    methods=["POST"]
)
def afc_natija(turnir_id, oyin_id):
    if not turnir_admin():
        abort(403)

    natija = request.form.get("natija")

    if natija not in ("1-0", "0-1", "1/2-1/2"):
        abort(400)

    conn = shaxmat_db()

    game = conn.execute("""
        SELECT id
        FROM turnir_oyinlari
        WHERE id=? AND turnir_id=? AND bosqich='liga'
    """, (oyin_id, turnir_id)).fetchone()

    if not game:
        conn.close()
        abort(404)

    conn.execute("""
        UPDATE turnir_oyinlari
        SET natija=?
        WHERE id=? AND turnir_id=? AND bosqich='liga'
    """, (natija, oyin_id, turnir_id))

    conn.commit()
    conn.close()

    return redirect(url_for("shaxmat_turnir"))


@app.route("/shaxmat/afc/<int:turnir_id>/jadval")
def afc_jadval_sahifasi(turnir_id):
    conn = shaxmat_db()

    turnir = conn.execute("""
        SELECT id, nom, sana, holat
        FROM shaxmat_turnirlar
        WHERE id=? AND turnir_turi='afc_elite'
    """, (turnir_id,)).fetchone()

    if not turnir:
        conn.close()
        abort(404)

    jadval = afc_jadval(conn, turnir_id)

    conn.close()

    return render_template(
        "afc_elite.html",
        turnir=turnir,
        jadval=jadval,
        admin=turnir_admin()
    )

# ==========================================
# AFC ELITE TIZIMI YAKUNI
# ==========================================

# ==========================================
# SHAXMAT TURNIRI — UMUMIY RO'YXAT
# ==========================================

@app.route("/shaxmat/afc")
def afc_turnirlar_sahifasi():
    conn = shaxmat_db()
    from afc_elite.db import afc_bazasini_yangilash
    afc_bazasini_yangilash(conn)

    rows = conn.execute("""
        SELECT t.id, t.nom, t.sana, t.holat,
               COUNT(i.telegram_id) AS qatnashchilar
        FROM shaxmat_turnirlar t
        LEFT JOIN turnir_ishtirokchilari i ON i.turnir_id=t.id
        WHERE t.turnir_turi='afc_elite'
        GROUP BY t.id
        ORDER BY t.id DESC
    """).fetchall()

    conn.close()

    return render_template(
        "afc_elite_list.html",
        turnirlar=rows,
        admin=turnir_admin()
    )

# ==========================================

# ==========================================
# SHAXMAT TURNIRI — TOP-16 PLEY-OFF
# ==========================================

from afc_elite.playoff import (
    pleyoff_yaratish,
    pleyoff_keyingi_bosqich
)


@app.route("/shaxmat/afc/<int:turnir_id>/pleyoff-yaratish", methods=["POST"])
def afc_pleyoff_yaratish_route(turnir_id):
    if not turnir_admin():
        abort(403)

    conn = shaxmat_db()
    turnir = conn.execute("""
        SELECT id, turnir_turi
        FROM shaxmat_turnirlar WHERE id=?
    """, (turnir_id,)).fetchone()

    if not turnir or turnir["turnir_turi"] != "afc_elite":
        conn.close()
        abort(404)

    try:
        jadval = afc_jadval(conn, turnir_id)
        pleyoff_yaratish(conn, turnir_id, jadval)
    except ValueError as e:
        conn.close()
        return str(e), 400

    conn.close()
    return redirect(url_for("afc_jadval_sahifasi", turnir_id=turnir_id))


@app.route(
    "/shaxmat/afc/<int:turnir_id>/pleyoff-natija/<int:oyin_id>",
    methods=["POST"]
)
def afc_pleyoff_natija_route(turnir_id, oyin_id):
    if not turnir_admin():
        abort(403)

    natija = request.form.get("natija")
    if natija not in ("1-0", "0-1"):
        abort(400)

    conn = shaxmat_db()
    conn.execute("""
        UPDATE turnir_oyinlari
        SET natija=?
        WHERE id=? AND turnir_id=?
        AND bosqich IN ('1/8 final', 'Chorak final', 'Yarim final', 'Final')
    """, (natija, oyin_id, turnir_id))

    conn.commit()
    conn.close()
    return redirect(url_for("afc_jadval_sahifasi", turnir_id=turnir_id))


@app.route(
    "/shaxmat/afc/<int:turnir_id>/pleyoff-keyingi",
    methods=["POST"]
)
def afc_pleyoff_keyingi_route(turnir_id):
    if not turnir_admin():
        abort(403)

    conn = shaxmat_db()
    try:
        yangi = pleyoff_keyingi_bosqich(conn, turnir_id)

        if yangi == "Final":
            conn.execute("""
                UPDATE shaxmat_turnirlar
                SET holat='Yakunlandi'
                WHERE id=?
            """, (turnir_id,))
            conn.commit()

    except ValueError as e:
        conn.close()
        return str(e), 400

    conn.close()
    return redirect(url_for("afc_jadval_sahifasi", turnir_id=turnir_id))

# ==========================================


@app.route("/shaxmat/afc/<int:turnir_id>/kuzatish")
def afc_oyinlarni_kuzatish(turnir_id):
    conn = shaxmat_db()
    turnir = conn.execute("""
        SELECT id, nom, sana FROM shaxmat_turnirlar
        WHERE id=? AND turnir_turi='afc_elite'
    """, (turnir_id,)).fetchone()

    if not turnir:
        conn.close()
        abort(404)

    games = conn.execute("""
        SELECT id, raund, oq_ism, qora_ism, natija, bosqich
        FROM turnir_oyinlari
        WHERE turnir_id=?
        ORDER BY raund, id
    """, (turnir_id,)).fetchall()

    conn.close()
    return render_template(
        "afc_kuzatuv.html",
        turnir=turnir,
        games=games,
        game=None
    )


@app.route("/shaxmat/afc/<int:turnir_id>/kuzatish/<int:oyin_id>")
def afc_bitta_oyinni_kuzatish(turnir_id, oyin_id):
    conn = shaxmat_db()
    game = conn.execute("""
        SELECT id, turnir_id, oq_ism, qora_ism, natija, raund
        FROM turnir_oyinlari
        WHERE id=? AND turnir_id=?
    """, (oyin_id, turnir_id)).fetchone()

    turnir = conn.execute("""
        SELECT id, nom FROM shaxmat_turnirlar WHERE id=?
    """, (turnir_id,)).fetchone()
    conn.close()

    if not game or not turnir:
        abort(404)

    return render_template(
        "afc_kuzatuv.html",
        turnir=turnir,
        games=[],
        game=game
    )

