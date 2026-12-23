def pleyoff_bazasini_yarat(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS turnir_pleyoff_seed (
            turnir_id INTEGER NOT NULL,
            telegram_id BIGINT NOT NULL,
            seed INTEGER NOT NULL,
            PRIMARY KEY (turnir_id, telegram_id),
            UNIQUE (turnir_id, seed)
        )
    """)
    conn.commit()


def pleyoff_yaratish(conn, turnir_id, jadval):
    pleyoff_bazasini_yarat(conn)

    if len(jadval) < 16:
        raise ValueError("Pley-off uchun 16 nafar shaxmatchi kerak.")

    mavjud = conn.execute("""
        SELECT id FROM turnir_oyinlari
        WHERE turnir_id=? AND bosqich='1/8 final'
    """, (turnir_id,)).fetchall()

    if mavjud:
        raise ValueError("Pley-off juftliklari avval yaratilgan.")

    games = conn.execute("""
        SELECT raund, natija
        FROM turnir_oyinlari
        WHERE turnir_id=? AND bosqich='liga'
    """, (turnir_id,)).fetchall()

    if len(games) != 128:
        raise ValueError("8 turdagi barcha 128 ta o'yin yakunlanishi kerak.")

    if any(g["natija"] == "Kutilmoqda" for g in games):
        raise ValueError("Barcha liga natijalarini kiriting.")

    if max(g["raund"] for g in games) != 8:
        raise ValueError("Liga bosqichining 8 turi hali tugamagan.")

    top16 = jadval[:16]

    for seed, p in enumerate(top16, 1):
        conn.execute("""
            INSERT INTO turnir_pleyoff_seed
            (turnir_id, telegram_id, seed)
            VALUES (?, ?, ?)
        """, (turnir_id, p["telegram_id"], seed))

    # 1-o'rin - 16-o'rin, 2-o'rin - 15-o'rin va hokazo.
    for i in range(8):
        oq = top16[i]
        qora = top16[15-i]

        conn.execute("""
            INSERT INTO turnir_oyinlari
            (turnir_id, raund, oq_id, qora_id,
             oq_ism, qora_ism, natija, bosqich)
            VALUES (?, 9, ?, ?, ?, ?, 'Kutilmoqda', '1/8 final')
        """, (
            turnir_id,
            oq.get("telegram_id"),
            qora.get("telegram_id"),
            oq["ism"],
            qora["ism"]
        ))

    conn.commit()


def pleyoff_keyingi_bosqich(conn, turnir_id):
    bosqichlar = {
        "1/8 final": ("Chorak final", 10),
        "Chorak final": ("Yarim final", 11),
        "Yarim final": ("Final", 12)
    }

    oldingi = None

    for nom in bosqichlar:
        rows = conn.execute("""
            SELECT * FROM turnir_oyinlari
            WHERE turnir_id=? AND bosqich=?
            ORDER BY id
        """, (turnir_id, nom)).fetchall()

        if rows:
            oldingi = nom
            break

    if not oldingi:
        raise ValueError("Boshlanishi kerak bo'lgan pley-off bosqichi topilmadi.")

    yangi, raund = bosqichlar[oldingi]
    games = conn.execute("""
        SELECT * FROM turnir_oyinlari
        WHERE turnir_id=? AND bosqich=?
        ORDER BY id
    """, (turnir_id, oldingi)).fetchall()

    if any(g["natija"] == "Kutilmoqda" for g in games):
        raise ValueError("Oldingi bosqichdagi barcha natijalarni kiriting.")

    if yangi == "Chorak final" and len(games) != 8:
        raise ValueError("1/8 finalda 8 ta o'yin bo'lishi kerak.")
    if yangi == "Yarim final" and len(games) != 4:
        raise ValueError("Chorak finalda 4 ta o'yin bo'lishi kerak.")
    if yangi == "Final" and len(games) != 2:
        raise ValueError("Yarim finalda 2 ta o'yin bo'lishi kerak.")

    winners = []
    for g in games:
        if g["natija"] == "1-0":
            winners.append((g["oq_id"], g["oq_ism"]))
        elif g["natija"] == "0-1":
            winners.append((g["qora_id"], g["qora_ism"]))
        else:
            raise ValueError("Pley-offda durang natijani tay-brekdan keyin hal qiling.")

    # Turnir setkasini saqlash:
    # 1/8 finaldagi juftliklar: 1-16, 2-15, ... 8-9.
    # Keyingi bosqichda setka bo'yicha qarama-qarshi juftliklar uchrashadi.
    if oldingi == "1/8 final":
        order = [0, 7, 3, 4, 1, 6, 2, 5]
        winners = [winners[i] for i in order]
    elif oldingi == "Chorak final":
        winners = [winners[0], winners[3], winners[1], winners[2]]
    elif oldingi == "Yarim final":
        winners = [winners[0], winners[1]]

    for i in range(0, len(winners), 2):
        oq = winners[i]
        qora = winners[i+1]

        conn.execute("""
            INSERT INTO turnir_oyinlari
            (turnir_id, raund, oq_id, qora_id,
             oq_ism, qora_ism, natija, bosqich)
            VALUES (?, ?, ?, ?, ?, ?, 'Kutilmoqda', ?)
        """, (
            turnir_id, raund,
            oq[0], qora[0], oq[1], qora[1], yangi
        ))

    if yangi == "Final":
        conn.execute("""
            UPDATE shaxmat_turnirlar
            SET holat='Boshlandi'
            WHERE id=?
        """, (turnir_id,))

    conn.commit()
    return yangi
