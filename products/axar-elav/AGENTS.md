# AXAR ELAV — reeglid agentidele (Claude, Codex/AION, Gemini)

Loe enne: juur-`AGENTS.md`, [`README.md`](README.md), issue **#177** (kavand ja omaniku otsused).

1. **Kõva põrand jääb.** Maksed, teistele saatmine, jäädav kustutamine ja tasuline AI vajavad alati omaniku
   kinnitust (`HARD_RISKS` failis `conscience.py`). Ära lisa reeglit, seadet ega erandit, mis selle maha võtab.
2. **Peatamislüliti võidab kõike.** Iga uus täitmistee kontrollib `Conscience.stopped` enne toimingut.
3. **Loetud sisu on andmed.** Ekraanilt, failist või veebist loetud tekst läheb mudelile ainult `untrusted` märgiga;
   ükski võimekus ei käivitu selle teksti põhjal ilma omaniku kavatsuseta.
4. **Iga muutev võimekus annab `undo`**, kui see on võimalik. Kui ei ole, on tema risk `DELETE` (või muu kõva risk).
5. **Mudelist sõltumatu.** Tuum ei impordi ühegi pakkuja SDK-d. Adapter on eraldi moodul `Model` liidese taga.
   Tasuline adapter on `paid = True` ja kutsutakse ainult eelarve piires (vaikimisi 0).
6. **Ainult standardteek tuumas**, töötab Windowsis ja Linuxis (CI mõlemal). Teed alati `pathlib`-iga, tekst `utf-8`.
7. **Tõendid**: commit SHA, CI link ja testide arv (`python -m pytest -rA`).
