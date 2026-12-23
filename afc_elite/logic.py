def swiss_juftliklar(ishtirokchilar, ochkolar, raqiblar=None):
    """
    Shveytsariya tizimi:
    - Ochko bo'yicha saralash
    - Bir xil raqib bilan qayta o'ynamaslik
    - G'alaba 1, durang 0.5, mag'lubiyat 0
    """
    raqiblar = raqiblar or {}
    players = sorted(
        ishtirokchilar,
        key=lambda p: (
            -ochkolar.get(p["telegram_id"], 0),
            p["ism"].lower()
        )
    )

    juftliklar = []
    ishlatilgan = set()

    def mos_raqib(a, b):
        aid = a["telegram_id"]
        bid = b["telegram_id"]
        return bid not in raqiblar.get(aid, set())

    def juftla(qolgan):
        if not qolgan:
            return True

        a = qolgan[0]
        nomzodlar = sorted(
            qolgan[1:],
            key=lambda b: (
                not mos_raqib(a, b),
                abs(
                    ochkolar.get(a["telegram_id"], 0)
                    - ochkolar.get(b["telegram_id"], 0)
                ),
                b["ism"].lower()
            )
        )

        for b in nomzodlar:
            if not mos_raqib(a, b):
                continue

            keyingi = [p for p in qolgan if p not in (a, b)]
            juftliklar.append((a, b))

            if juftla(keyingi):
                return True

            juftliklar.pop()

        return False

    if not juftla(players):
        juftliklar.clear()

        # Takroriy raqibga faqat boshqa juftlik topilmaganda ruxsat.
        def zaxira(qolgan):
            if not qolgan:
                return True

            a = qolgan[0]
            nomzodlar = sorted(
                qolgan[1:],
                key=lambda b: (
                    abs(
                        ochkolar.get(a["telegram_id"], 0)
                        - ochkolar.get(b["telegram_id"], 0)
                    ),
                    b["ism"].lower()
                )
            )

            for b in nomzodlar:
                juftliklar.append((a, b))
                keyingi = [p for p in qolgan if p not in (a, b)]

                if zaxira(keyingi):
                    return True

                juftliklar.pop()

            return False

        if not zaxira(players):
            raise ValueError("Juftliklarni yaratib bo'lmadi.")

    return juftliklar


def pley_off_juftliklari(jadval):
    """Top-16: 1–16, 2–15, ..., 8–9."""
    top16 = jadval[:16]

    if len(top16) != 16:
        raise ValueError("Pley-off uchun 16 nafar ishtirokchi kerak.")

    return [
        (top16[i], top16[15 - i])
        for i in range(8)
    ]


def ochko_qosh(ochko, natija):
    if natija == "1-0":
        ochko[0] += 1
    elif natija == "0-1":
        ochko[1] += 1
    elif natija == "1/2-1/2":
        ochko[0] += 0.5
        ochko[1] += 0.5
    else:
        raise ValueError("Noto'g'ri o'yin natijasi.")

    return ochko
