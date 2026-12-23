from afc_elite.logic import swiss_juftliklar


def afc_bazasini_yangilash(conn):
    conn.execute("""
        ALTER TABLE shaxmat_turnirlar
        ADD COLUMN IF NOT EXISTS turnir_turi TEXT DEFAULT 'aylana'
    """)

    conn.execute("""
        ALTER TABLE turnir_oyinlari
        ADD COLUMN IF NOT EXISTS bosqich TEXT DEFAULT 'liga'
    """)

    conn.commit()


def afc_turnir_yaratish(conn, nom, sana):
    afc_bazasini_yangilash(conn)

    cur = conn.execute("""
        INSERT INTO shaxmat_turnirlar
        (nom, sana, holat, turnir_turi)
        VALUES (?, ?, 'Ochiq', 'afc_elite')
        RETURNING id
    """, (nom, sana))

    row = cur.fetchone()
    conn.commit()
    return row["id"]


def afc_jadval(conn, turnir_id):
    players = conn.execute("""
        SELECT telegram_id, ism
        FROM turnir_ishtirokchilari
        WHERE turnir_id=?
    """, (turnir_id,)).fetchall()

    scores = {
        p["telegram_id"]: {
            "ism": p["ism"],
            "ochko": 0.0,
            "galaba": 0
        }
        for p in players
    }

    games = conn.execute("""
        SELECT oq_id, qora_id, natija
        FROM turnir_oyinlari
        WHERE turnir_id=? AND bosqich='liga'
    """, (turnir_id,)).fetchall()

    for g in games:
        oq = g["oq_id"]
        qora = g["qora_id"]
        natija = g["natija"]

        if natija == "1-0":
            if oq in scores:
                scores[oq]["ochko"] += 1
                scores[oq]["galaba"] += 1
        elif natija == "0-1":
            if qora in scores:
                scores[qora]["ochko"] += 1
                scores[qora]["galaba"] += 1
        elif natija == "1/2-1/2":
            if oq in scores:
                scores[oq]["ochko"] += 0.5
            if qora in scores:
                scores[qora]["ochko"] += 0.5

    return sorted(
        scores.values(),
        key=lambda p: (-p["ochko"], -p["galaba"], p["ism"].lower())
    )


def afc_keyingi_turni_yaratish(conn, turnir_id):
    afc_bazasini_yangilash(conn)

    turnir = conn.execute("""
        SELECT holat, turnir_turi
        FROM shaxmat_turnirlar
        WHERE id=?
    """, (turnir_id,)).fetchone()

    if not turnir or turnir["turnir_turi"] != "afc_elite":
        raise ValueError("AFC Elite turniri topilmadi.")

    if turnir["holat"] != "Boshlandi":
        raise ValueError("Turnir avval boshlanishi kerak.")

    players = conn.execute("""
        SELECT telegram_id, ism
        FROM turnir_ishtirokchilari
        WHERE turnir_id=?
        ORDER BY telegram_id
    """, (turnir_id,)).fetchall()

    if len(players) != 32:
        raise ValueError("Turnirda aynan 32 nafar ishtirokchi bo'lishi kerak.")

    games = conn.execute("""
        SELECT raund, oq_id, qora_id, natija
        FROM turnir_oyinlari
        WHERE turnir_id=? AND bosqich='liga'
        ORDER BY raund
    """, (turnir_id,)).fetchall()

    if games:
        oxirgi = max(g["raund"] for g in games)
        oxirgi_games = [g for g in games if g["raund"] == oxirgi]

        if len(oxirgi_games) != 16 or any(
            g["natija"] == "Kutilmoqda" for g in oxirgi_games
        ):
            raise ValueError("Oldingi turning barcha natijalarini kiriting.")

        raund = oxirgi + 1
    else:
        raund = 1

    if raund > 8:
        raise ValueError("8 tur yakunlangan. Endi Top-16 pley-off bosqichi.")

    ochkolar = {
        p["telegram_id"]: 0.0
        for p in players
    }

    raqiblar = {p["telegram_id"]: set() for p in players}

    for g in games:
        oq, qora = g["oq_id"], g["qora_id"]
        natija = g["natija"]

        if qora is not None:
            raqiblar[oq].add(qora)
            raqiblar[qora].add(oq)

        if natija == "1-0":
            ochkolar[oq] += 1
        elif natija == "0-1":
            ochkolar[qora] += 1
        elif natija == "1/2-1/2":
            ochkolar[oq] += 0.5
            ochkolar[qora] += 0.5

    pairs = swiss_juftliklar(players, ochkolar, raqiblar)

    for oq, qora in pairs:
        conn.execute("""
            INSERT INTO turnir_oyinlari
            (turnir_id, raund, oq_id, qora_id,
             oq_ism, qora_ism, natija, bosqich)
            VALUES (?, ?, ?, ?, ?, ?, 'Kutilmoqda', 'liga')
        """, (
            turnir_id, raund,
            oq["telegram_id"], qora["telegram_id"],
            oq["ism"], qora["ism"]
        ))

    conn.commit()
    return raund, len(pairs)
