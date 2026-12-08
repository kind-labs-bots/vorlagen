#!/usr/bin/env python3
"""umstieg.py (Variante Z, Brücke 1.7.0 -> 1.8.3): Prüf- und Hilfswerkzeug des Umstiegs Chief of Staff 1.8.3 (DE) für Bots auf 1.7.0 (r2) oder 1.8.1 (r3). Liegt im Repo kind-labs-bots/vorlagen an einem festen Commit,
der Paket-Text pinnt seinen SHA-256. Es liest nur profile.json, aktiv/STATE.txt und Dateien unter /workspace/kindlabs/<BOTID>/update-1.8.3/; es schreibt nur dorthin
(holen: payload/; state-schreiben: aktiv/STATE.txt) und holt nur von raw.githubusercontent.com, nur https, ohne Redirects, nur HTTP 200, mit SHA-256-Prüfung.
Aufruf: python3 umstieg.py MODUS BOTID [ARG...]
  holen BOTID COMMIT SUMS_SHA256   Payload laden und gegen SUMS-PAYLOAD.txt prüfen (nie überschreiben)
  holen-lokal BOTID QUELLDIR SUMS_SHA256   wie holen, aber aus einem lokalen Ordner (nur Test an der Box; gleiche Hash-Prüfung, nie überschreiben)
  vorpruefung BOTID                D/VORPRUEFUNG-KLCOS.txt: alle 11 klcos-de-Namen müssen 'nicht gefunden' sein, sonst STOPP
  profil BOTID                     Vorbedingung: Beschreibung = r3-Grundprompt (1.8.1) oder r2-Grundprompt (1.7.0), Hash getrimmt; STATE vorhanden (r3) oder vorhanden bzw. fehlend (r2)
  sicherung BOTID                  D/SICHERUNG vollständig und byte-treu
  zustand BOTID                    die 11 geladenen Rümpfe gleich Paket
  profil-neu BOTID                 Beschreibung = neue 1.8.3-Beschreibung (Hash getrimmt)
  state-schreiben BOTID            STATE.txt: version: 1.8.3, 11 angewendet-Zeilen, rueckweg-Zeile; nur wenn die Beschreibung schon die neue ist (sonst fail closed)
  rueckweg-state BOTID             Rückweg Schritt 5: STATE.txt aus STATE-alt.txt wiederherstellen; war sie vorher nicht da, nur löschen, wenn das Paket sie angelegt hat (Marke und Hash)
  rueckweg-basis BOTID             Rückweg Schritt 5: BESCHREIBUNG-BASIS.txt wiederherstellen oder nur die Umstiegszeile löschen
  nachher BOTID                    Gesamtprüfung nach dem Umstieg (Profil, STATE, G4-Beleg, K2 live)
Ausgabe endet mit BESTANDEN oder NICHT BESTANDEN (Exit 0 nur bei BESTANDEN)."""
import sys, os, re, json, hashlib, subprocess, tempfile, shutil
AGENTS = "/home/box/agent-data/agents"
KL = "/workspace/kindlabs"
RAW = "https://raw.githubusercontent.com/kind-labs-bots/vorlagen"
REPOPFAD = "vorlagen/chief-of-staff/de/umstieg-1.8.3-z"
CURL_PROTO = "=https"
R3 = "ec8186da27a5e36ea45eb012f2d5095e7e493f27344ad9b7c8ae55742b6a6455"
R2 = "721d07ee049328afd2cd608f572a3800d4fe123f3fdce3a0fc19efdf565c2e35"
MARKE = "angelegt-von: 1.8.3-paket"
KOPF_Z = ("vorlage: chief-of-staff\nsprache: de\nversion: 1.8.3\neingespielt: ausgeliefert 1.7.0 (Erstanlage durch das Umstiegspaket 1.8.3, keine Blöcke eingespielt)\n"
          "letzte_pruefung:\nfehlversuche_in_folge: 0\nfehlerhinweis_gegeben: nein\nupdate_hinweise_optout: nein\n" + MARKE + "\n")
NEU = "65c42d8d7c9b85e40c85c97d6b047447616fea6f3f33d26ded1fe26bbfbb97c4"
NEU_ZEICHEN = 17998
VERSION = "1.8.3"
NAMEN = ["klcos-de-morgen-briefing", "klcos-de-entscheidungsvorlage", "klcos-de-aussenkommunikation-pruefen", "klcos-de-aufgaben-nachhalten", "klcos-de-wochenrueckblick", "klcos-de-bereichs-landkarte", "klcos-de-erste-schritte", "klcos-de-katalog", "klcos-de-logo-vorschlag", "klcos-de-seele-pruefen", "klcos-de-update-pruefen"]
KERN_SKILLS = ["klcos-de-morgen-briefing", "klcos-de-bereichs-landkarte", "klcos-de-erste-schritte", "klcos-de-katalog"]
NOTE_KOPF = "Persönliche Note (chief-of-staff / de / note: "
DATEIEN = ["SUMS-PAYLOAD.txt", "umstieg.py", "beschreibung-neu.txt", "RELEASE-NOTES-1.8.3.md", "RUECKWEG-ANLEITUNG.md"]
PLATZHALTER = "@" + "@"
FAIL = []

def sha(b): return hashlib.sha256(b).hexdigest()
def trim(s): return s.replace("\r\n", "\n").strip()
def ohne_g4_bytes(b):
    """STATE-Inhalt ohne die Zeilen, die das Update selbst später fortschreibt (G4: angewendet_sha256: BESCHREIBUNG ...; Update-Prüfung: letzte_pruefung, fehlversuche_in_folge, fehlerhinweis_gegeben), ohne Leerzeilen: Grundlage des Hashes in SICHERUNG/STATE-NEU-SHA.txt. Alle anderen Zeilen (auch update_hinweise_optout, version, angewendet, rueckweg, Marke) zählen."""
    return "".join(x + "\n" for x in b.decode("utf-8").split("\n") if x and not x.startswith(("angewendet_sha256: BESCHREIBUNG ", "letzte_pruefung:", "fehlversuche_in_folge:", "fehlerhinweis_gegeben:"))).encode("utf-8")
def pr(ok, msg):
    print(("OK     " if ok else "FEHLER ") + msg)
    if not ok: FAIL.append(msg)
def fertig():
    print("\n" + ("BESTANDEN" if not FAIL else f"NICHT BESTANDEN ({len(FAIL)} Fehler)"))
    return 0 if not FAIL else 1
def rd(p):
    return open(p, encoding="utf-8", newline="").read() if os.path.exists(p) else None
def rdb(p):
    return open(p, "rb").read() if os.path.exists(p) else None
def pfade(B):
    if not re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", B or ""): raise SystemExit("ABBRUCH-BOTID")
    D = f"{KL}/{B}/update-1.8.3"
    return dict(D=D, P=D + "/payload", S=D + "/SICHERUNG", prof=f"{AGENTS}/{B}/profile.json", state=f"{KL}/{B}/aktiv/STATE.txt",
                basis=f"{KL}/{B}/aktiv/BESCHREIBUNG-BASIS.txt")
def rw(p):
    """Soll-Hash der Rückweg-Anleitung: aus der (per holen gegen den Paket-Text-Pin geprüften) SUMS-PAYLOAD.txt; kein eigener Hash im Skript (sonst Zirkel: Anleitung nennt den Hash dieses Skripts)."""
    m = [l.split("  ", 1)[0] for l in (rd(p["P"] + "/SUMS-PAYLOAD.txt") or "").split("\n") if l.endswith("  RUECKWEG-ANLEITUNG.md")]
    return m[0] if len(m) == 1 and re.fullmatch("[0-9a-f]{64}", m[0]) else None
def beschr(p):
    t = rd(p["prof"])
    if t is None: return None
    d = json.loads(t).get("description")
    return d if isinstance(d, str) else None

def curl(url, ziel, maxb="262144"):
    r = subprocess.run(["curl", "-sS", "--proto", CURL_PROTO, "--max-redirs", "0", "--connect-timeout", "10", "--max-time", "60", "--max-filesize", maxb,
                        "-o", ziel, "-w", "%{http_code}", url], capture_output=True, text=True)
    return r.returncode == 0 and r.stdout == "200", f"curl={r.returncode} http={r.stdout}"

def holen(B, commit, sums_sha): return _holen(B, commit, sums_sha, None)
def holen_lokal(B, quelle, sums_sha): return _holen(B, None, sums_sha, quelle)
def _holen(B, commit, sums_sha, quelle):
    p = pfade(B)
    if quelle is None:
        if not re.fullmatch("[0-9a-f]{40}", commit or ""): raise SystemExit("ABBRUCH-COMMIT")
    elif not os.path.isabs(quelle) or not os.path.isdir(quelle): raise SystemExit("ABBRUCH-QUELLE")
    if not re.fullmatch("[0-9a-f]{64}", sums_sha or ""): raise SystemExit("ABBRUCH-SUMS-HASH")
    base = None if quelle is not None else f"{RAW}/{commit}/{REPOPFAD}"
    os.makedirs(p["P"], exist_ok=True)
    def lade(rel, soll):
        ziel = f"{p['P']}/{rel}"
        if os.path.exists(ziel):
            pr(sha(rdb(ziel)) == soll, f"{rel}: vorhanden, Hash gleich Soll (nichts überschrieben)")
            return
        os.makedirs(os.path.dirname(ziel), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p["P"], prefix=".kl.tmp-"); os.close(fd)
        if quelle is None: ok, info = curl(f"{base}/{rel}", tmp)
        else:
            qf = os.path.join(quelle, rel); ok = os.path.isfile(qf) and not os.path.islink(qf)
            if ok: shutil.copyfile(qf, tmp)
            info = "lokal " + qf
        if not ok:
            os.unlink(tmp); pr(False, f"{rel}: ABBRUCH-NETZ {info}"); return
        if sha(rdb(tmp)) != soll:
            os.unlink(tmp); pr(False, f"{rel}: ABBRUCH-HASH"); return
        os.chmod(tmp, 0o644)
        try: os.link(tmp, ziel); pr(True, f"{rel}: geladen, Hash gleich Soll")
        except FileExistsError: pr(False, f"{rel}: ABBRUCH-VORHANDEN")
        os.unlink(tmp)
    lade("SUMS-PAYLOAD.txt", sums_sha)
    if FAIL: return fertig()
    erwartet = set(DATEIEN[1:]) | {f"skills/{n}/{x}" for n in NAMEN for x in ("SKILL.md", "DESCRIPTION.txt")}
    z = [l for l in rd(f"{p['P']}/SUMS-PAYLOAD.txt").split("\n") if l]
    m = [re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9][A-Za-z0-9._/-]*)", l) for l in z]
    pr(all(m), "SUMS-PAYLOAD.txt: alle Zeilen im Format 'sha256  relativer Pfad'")
    if not all(m): return fertig()
    eintraege = {x.group(2): x.group(1) for x in m}
    pr(len(eintraege) == len(z) and set(eintraege) == erwartet and not any(".." in k.split("/") for k in eintraege),
       f"SUMS-PAYLOAD.txt: genau die erwarteten {len(erwartet)} Dateien, keine weiteren, kein '..'")
    if FAIL: return fertig()
    for rel in sorted(eintraege): lade(rel, eintraege[rel])
    if FAIL: return fertig()
    for rel in sorted(eintraege):
        pr(PLATZHALTER not in rdb(f"{p['P']}/{rel}").decode("utf-8"), f"{rel}: kein Platzhalter {PLATZHALTER}")
    pr(sha(rdb(f"{p['P']}/beschreibung-neu.txt")) == NEU, "beschreibung-neu.txt: Hash gleich eingebautem Soll (1.8.3-Beschreibung)")
    pr(rw(p) is not None and sha(rdb(f"{p['P']}/RUECKWEG-ANLEITUNG.md")) == rw(p), "RUECKWEG-ANLEITUNG.md: Hash gleich Eintrag in SUMS-PAYLOAD.txt")
    b = rdb(p["D"] + "/umstieg.py")
    pr(b is None or b == rdb(f"{p['P']}/umstieg.py"), "umstieg.py im Ordner D gleich umstieg.py im Payload")
    print(f"HOLEN OK {len(eintraege)} Dateien, SUMS-PAYLOAD sha256 {sums_sha[:12]}")
    return fertig()

def vorpruefung(B):
    p = pfade(B); t = rd(p["D"] + "/VORPRUEFUNG-KLCOS.txt")
    pr(t is not None, "VORPRUEFUNG-KLCOS.txt vorhanden")
    z = {}
    for l in (t or "").split("\n"):
        if not l.strip(): continue
        f = [x.strip() for x in l.split("|", 2)]
        pr(len(f) == 3 and f[0] in NAMEN and f[1] in ("nicht gefunden", "geladen"), f"Zeile gültig: {l[:80]!r}")
        if len(f) == 3: z.setdefault(f[0], []).append(f[1])
    pr(set(z) == set(NAMEN) and all(len(v) == 1 for v in z.values()), f"genau eine Zeile je Name, {len(z)} von {len(NAMEN)} Namen")
    for n in NAMEN:
        s = z.get(n, ["fehlt"])[0]
        pr(s == "nicht gefunden", f"{n}: {s}" + ("" if s == "nicht gefunden" else "  -> STOPP: halber Stand, nichts weiter"))
    return fertig()

def profil(B):
    p = pfade(B); d = beschr(p)
    pr(d is not None, "profile.json lesbar, Feld description vorhanden")
    if d is None: return fertig()
    h = sha(trim(d).encode())
    pr(not [x for x in d.split("\n") if x.startswith(NOTE_KOPF)], "keine Persönliche Note (Note-Kopfzeile) in der Beschreibung (nicht Teil dieses Pakets)")
    pr(h != NEU, "Beschreibung ist nicht schon die 1.8.3-Beschreibung" + ("" if h != NEU else "  -> STOPP: Umstieg schon erfolgt"))
    pr(h in (R3, R2), f"Beschreibung = r3 (1.8.1) oder r2 (1.7.0) (sha256 getrimmt {h[:12]}, Soll r3 {R3[:12]} oder r2 {R2[:12]})")
    s = rd(p["state"])
    if h == R2 and s is None:
        pr(True, "aktiv/STATE.txt fehlt (Zweig Z, nur bei r2): das Paket legt sie nach 11 von 11 Skills an; STATE-alt wird 'fehlt'")
    else:
        pr(s is not None and s.strip() != "", "aktiv/STATE.txt vorhanden und nicht leer")
        v = [x for x in (s or "").split("\n") if x.startswith("version: ")]
        pr(len(v) == 1, f"STATE.txt: genau eine Zeile 'version: ' ({v})")
    if h in (R3, R2) and not FAIL: print("PROFIL R3 OK" if h == R3 else "PROFIL R2 OK")
    return fertig()

def sicherung(B):
    p = pfade(B); S = p["S"]
    pr(not os.path.exists(p["D"] + "/STOPP.txt"), "kein STOPP.txt")
    ba = rd(S + "/beschreibung-alt.txt"); d = beschr(p)
    pr(ba is not None and ba != "" and ba == d, "beschreibung-alt.txt ist byte-gleich der live profile.json (nicht abgeschrieben)")
    pr(ba is not None and sha(trim(ba).encode()) in (R3, R2), "beschreibung-alt.txt = r3 oder r2 (Hash getrimmt)")
    for f in ("routine-alt.txt", "erinnerung-alt.txt"):
        t = rd(f"{S}/{f}"); pr(t is not None and t.strip() != "", f"{f} vorhanden und nicht leer (bei 'keine': der Satz dazu)")
    st = rdb(p["state"]); sa = rdb(S + "/STATE-alt.txt")
    pr((st is not None and st == sa) or (st is None and sa == b"fehlt" and ba is not None and sha(trim(ba).encode()) == R2),
       "STATE-alt.txt: byte-gleich der live STATE.txt, oder genau 'fehlt' (es gibt keine STATE.txt; nur bei r2 zulässig)")
    pr(rd(S + "/PROFILPFAD.txt") == p["prof"], "PROFILPFAD.txt = Pfad der profile.json")
    pr(rd(S + "/STATEPFAD.txt") == p["state"], "STATEPFAD.txt = Pfad der STATE.txt")
    bs = rd(S + "/BASIS-alt.txt"); live = rdb(p["basis"])
    pr(bs is not None and ((bs == "fehlt" and live is None) or (live is not None and bs.encode() == live)),
       "BASIS-alt.txt: 'fehlt' (BESCHREIBUNG-BASIS.txt gibt es nicht) oder byte-gleich der live Datei")
    pr(rdb(S + "/RUECKWEG-ANLEITUNG.md") is not None and sha(rdb(S + "/RUECKWEG-ANLEITUNG.md")) == rw(p), "RUECKWEG-ANLEITUNG.md in SICHERUNG gleich Paket (Hash)")
    pr(rdb(p["P"] + "/RUECKWEG-ANLEITUNG.md") == rdb(S + "/RUECKWEG-ANLEITUNG.md"), "RUECKWEG-ANLEITUNG.md gleich Payload-Datei")
    return fertig()

def liste(D):
    L = {}
    for l in (rd(D + "/SKILLLISTE.txt") or "").split("\n"):
        f = [x.strip() for x in l.split("|", 2)]
        if len(f) == 3: L[f[0]] = f
    return L

def zustand(B):
    p = pfade(B); D = p["D"]; L = liste(D)
    pr(len([1 for l in (rd(D + "/SKILLLISTE.txt") or "").split("\n") if l.strip()]) == 11, "SKILLLISTE.txt: 11 Zeilen")
    ok = 0
    for n in NAMEN:
        t = L.get(n); b = rd(f"{D}/{n}.body.txt"); soll = rd(f"{p['P']}/skills/{n}/SKILL.md")
        geladen = bool(t) and t[1] == "ja"
        gleich = b is not None and soll is not None and sha(trim(b).encode()) == sha(trim(soll).encode())
        pfad = bool(t) and "bot-skills@" in t[2]
        pr(geladen and gleich and pfad, f"{n}: geladen={geladen} Rumpf-gleich={gleich} bot-skills@={pfad}")
        ok += geladen and gleich and pfad
    pr(ok == 11, f"{ok} von 11 gleich Paket")
    return fertig()

def profil_neu(B):
    p = pfade(B); d = beschr(p)
    h = sha(trim(d).encode()) if d is not None else None
    pr(h == NEU, f"Beschreibung = 1.8.3 (sha256 getrimmt {str(h)[:12]}, Soll {NEU[:12]})" + ("" if h == NEU else "  -> Profil evtl. erst im nächsten Zug sichtbar"))
    pr(d is not None and len(trim(d)) == NEU_ZEICHEN, f"Länge {len(trim(d)) if d is not None else None} Zeichen (Soll {NEU_ZEICHEN})")
    return fertig()

def skill_hashes(p):
    return {n: sha(trim(rd(f"{p['P']}/skills/{n}/SKILL.md")).encode()) for n in NAMEN}

def state_schreiben(B):
    p = pfade(B); s = rd(p["state"]); S = p["S"]; sa = rdb(S + "/STATE-alt.txt"); angelegt = False
    if s is None:
        ba = rd(S + "/beschreibung-alt.txt")
        pr(sa == b"fehlt" and ba is not None and sha(trim(ba).encode()) == R2, "STATE.txt fehlt: nur zulässig, wenn SICHERUNG/STATE-alt.txt genau 'fehlt' sagt und die gesicherte Beschreibung r2 (1.7.0) ist (Zweig Z)")
        if FAIL: return fertig()
        s = KOPF_Z; angelegt = True
    elif sa == b"fehlt":
        sh0 = rd(S + "/STATE-NEU-SHA.txt")
        pr(s.split("\n").count(MARKE) == 1 and sh0 is not None and sh0.strip() == sha(ohne_g4_bytes(s.encode())), "STATE.txt gab es vor dem Umstieg nicht (STATE-alt 'fehlt'): zulässig nur als Wiederholung, wenn das Paket sie selbst angelegt hat (Marke und Hash passen); sonst ist der Zustand unklar -> STOPP, STATE unverändert")
        if FAIL: return fertig()
        angelegt = True
    else:
        pr(sa is not None and sa != b"fehlt", "STATE.txt vorhanden und SICHERUNG/STATE-alt.txt ist ihre Kopie (nicht 'fehlt')")
        if FAIL: return fertig()
    z = s.split("\n")
    v = [x for x in z if x.startswith("version: ")]
    pr(len(v) == 1, "STATE.txt: genau eine Zeile 'version: '")
    pr(rdb(p["P"] + "/RUECKWEG-ANLEITUNG.md") is not None and sha(rdb(p["P"] + "/RUECKWEG-ANLEITUNG.md")) == rw(p), "Rückweg-Anleitung im Payload gleich Soll (SUMS-PAYLOAD.txt)")
    d = beschr(p); hd = sha(trim(d).encode()) if d is not None else None
    pr(hd == NEU, f"MUSS-1: Beschreibung in profile.json ist schon die 1.8.3-Beschreibung (sha256 getrimmt {str(hd)[:12]}, Soll {NEU[:12]}); sonst schreibe ich keine STATE" + ("" if hd == NEU else "  -> STATE unverändert"))
    if FAIL: return fertig()
    h = skill_hashes(p)
    neu = []
    for x in z:
        if x.startswith("version: "): neu.append("version: " + VERSION)
        elif x.startswith("angewendet: klcos-de-") or x.startswith("rueckweg:"): continue
        elif x == "": continue
        else: neu.append(x)
    neu += [f"angewendet: {n} {h[n]}" for n in NAMEN]
    neu.append(f"rueckweg: {p['S']}/RUECKWEG-ANLEITUNG.md {rw(p)}")
    tmp = p["state"] + ".kl.tmp"
    os.makedirs(os.path.dirname(p["state"]), exist_ok=True)
    open(tmp, "w", encoding="utf-8", newline="").write("".join(x + "\n" for x in neu))
    os.replace(tmp, p["state"])
    if angelegt:
        open(S + "/STATE-NEU-SHA.txt", "w", encoding="utf-8", newline="").write(sha(ohne_g4_bytes("".join(x + "\n" for x in neu).encode("utf-8"))) + "\n")
    open(p["D"] + "/STATE-neu.txt", "w", encoding="utf-8", newline="").write("".join(x + "\n" for x in neu))
    print(f"STATE.txt geschrieben{' (neu angelegt, Marke und Hash in SICHERUNG/STATE-NEU-SHA.txt)' if angelegt else ''}: version: {VERSION}, {len(NAMEN)} angewendet-Zeilen, rueckweg-Zeile; Kopie D/STATE-neu.txt")
    return fertig()

def rueckweg_basis(B):
    """Rückweg Schritt 5, Teil Basis-Datei: BASIS-alt.txt zurückkopieren (byte-gleich) oder, wenn dort 'fehlt' steht, BESCHREIBUNG-BASIS.txt nur löschen,
    wenn ihr Inhalt exakt die vom Umstieg angelegte Zeile ist. Jeder andere Inhalt: nicht löschen, NICHT BESTANDEN."""
    p = pfade(B); S = p["S"]; live = p["basis"]; ba = rdb(S + "/BASIS-alt.txt")
    pr(ba is not None and len(ba) > 0, "SICHERUNG/BASIS-alt.txt vorhanden und nicht leer")
    if ba is None or len(ba) == 0: return fertig()
    if ba == b"fehlt":
        soll = ("angewendet_sha256: BESCHREIBUNG " + NEU + "\n").encode()
        if not os.path.exists(live): pr(True, "BASIS-alt war 'fehlt'; BESCHREIBUNG-BASIS.txt gibt es nicht (nichts zu tun)")
        elif rdb(live) == soll: os.unlink(live); pr(not os.path.exists(live), "BASIS-alt war 'fehlt'; BESCHREIBUNG-BASIS.txt war genau die Umstiegszeile und ist gelöscht")
        else: pr(False, "BASIS-alt war 'fehlt', aber BESCHREIBUNG-BASIS.txt hat anderen Inhalt: NICHT gelöscht, bitte melden")
    else:
        pr(ba.startswith(b"angewendet_sha256:"), "BASIS-alt.txt beginnt mit 'angewendet_sha256:'")
        if ba.startswith(b"angewendet_sha256:"):
            tmp = live + ".kl.tmp"; open(tmp, "wb").write(ba); os.replace(tmp, live)
            pr(rdb(live) == ba, "BESCHREIBUNG-BASIS.txt aus BASIS-alt.txt byte-gleich wiederhergestellt")
    return fertig()

def rueckweg_state(B):
    """Rückweg Schritt 5, Teil STATE: STATE-alt.txt zurückkopieren (byte-gleich) oder, wenn dort 'fehlt' steht, STATE.txt nur löschen, wenn das Paket sie angelegt hat:
    genau eine Marke UND sha256(Inhalt ohne die vom Update fortgeschriebenen Zeilen) = SICHERUNG/STATE-NEU-SHA.txt. Jeder andere Zustand: nicht löschen, NICHT BESTANDEN."""
    p = pfade(B); S = p["S"]; live = p["state"]; sa = rdb(S + "/STATE-alt.txt")
    pr(sa is not None and len(sa) > 0, "SICHERUNG/STATE-alt.txt vorhanden und nicht leer")
    if sa is None or len(sa) == 0: return fertig()
    if sa == b"fehlt":
        st = rdb(live)
        if st is None: pr(True, "STATE-alt war 'fehlt'; STATE.txt gibt es nicht (nichts zu tun)")
        else:
            sh = rd(S + "/STATE-NEU-SHA.txt")
            ok1 = st.decode("utf-8", "replace").split("\n").count(MARKE) == 1
            ok2 = sh is not None and re.fullmatch("[0-9a-f]{64}", sh.strip() or "") is not None and sh.strip() == sha(ohne_g4_bytes(st))
            pr(ok1, f"STATE trägt genau einmal die Paket-Marke '{MARKE}'")
            pr(ok2, "sha256 der STATE (ohne die vom Update fortgeschriebenen Zeilen G4/letzte_pruefung/fehlversuche_in_folge/fehlerhinweis_gegeben) = Wert in SICHERUNG/STATE-NEU-SHA.txt (das Paket hat sie selbst angelegt und niemand sonst hat sie geändert)")
            if ok1 and ok2: os.unlink(live); pr(not os.path.exists(live), "STATE-alt war 'fehlt'; STATE.txt stammt vom Paket und ist gelöscht (aktiv/ bleibt, K liest nur die Datei)")
            else: pr(False, "STATE-alt war 'fehlt', aber die STATE.txt ist nicht sicher vom Paket: NICHT gelöscht, bitte melden")
    else:
        tmp = live + ".kl.tmp"; open(tmp, "wb").write(sa); os.replace(tmp, live)
        pr(rdb(live) == sa, "STATE.txt aus STATE-alt.txt byte-gleich wiederhergestellt")
    return fertig()

def k2(p, B, version):
    up = rd(f"{p['P']}/skills/klcos-de-update-pruefen/SKILL.md").split("\n")
    z = [l.strip() for l in up if l.strip().startswith("python3 -c 'import sys,re,json,os; B,L,V=")]
    if len(z) != 1: return "K2-NICHT-EINDEUTIG"
    line = z[0].replace('"/home/box/agent-data/agents/"', '"' + AGENTS + '/"').replace('"/workspace/kindlabs/"', '"' + KL + '/"')
    line = line[:line.rindex("'") + 1]
    code = line[len("python3 -c "):].strip()[1:-1]
    r = subprocess.run([sys.executable, "-c", code, B, "de", version], capture_output=True, text=True, timeout=30)
    err = r.stderr.strip().splitlines()
    return (r.stdout.strip() or (err[-1] if err else "")) + ("" if r.returncode == 0 else f" (exit {r.returncode})")

def nachher(B):
    p = pfade(B); D = p["D"]
    d = beschr(p); h = sha(trim(d).encode()) if d is not None else None
    pr(h == NEU, f"profile.json: Beschreibung = 1.8.3 (sha256 getrimmt {str(h)[:12]}, Soll {NEU[:12]})")
    pr(d is not None and len(trim(d)) <= 18000, f"Beschreibung {len(trim(d)) if d else None} Zeichen (<= 18000)")
    s = rd(p["state"]); z = (s or "").split("\n")
    pr(s is not None, "STATE.txt vorhanden")
    pr(z.count("version: " + VERSION) == 1 and len([x for x in z if x.startswith("version: ")]) == 1, "STATE: genau eine Zeile 'version: 1.8.3'")
    pr(not [x for x in z if x.startswith("test:")] and "-test" not in (s or ""), "STATE: keine test-Zeile, kein '-test'")
    sa = rdb(p["S"] + "/STATE-alt.txt")
    if sa == b"fehlt":
        pr(z.count(MARKE) == 1, f"STATE: genau eine Paket-Marke '{MARKE}' (STATE-alt war 'fehlt': das Paket hat sie angelegt)")
        sh = rd(p["S"] + "/STATE-NEU-SHA.txt")
        pr(sh is not None and sh.strip() == sha(ohne_g4_bytes((s or "").encode("utf-8"))), "SICHERUNG/STATE-NEU-SHA.txt = sha256 der STATE ohne die vom Update fortgeschriebenen Zeilen")
    else:
        pr(MARKE not in z, "STATE: keine Paket-Marke (die STATE gab es schon vor dem Umstieg)")
    hs = skill_hashes(p)
    for n in NAMEN:
        pr(z.count(f"angewendet: {n} {hs[n]}") == 1 and len([x for x in z if x.startswith(f"angewendet: {n} ")]) == 1, f"STATE: angewendet {n} (Hash Rumpf)")
    rwz = f"rueckweg: {p['S']}/RUECKWEG-ANLEITUNG.md {rw(p)}"
    pr(rw(p) is not None and z.count(rwz) == 1 and len([x for x in z if x.startswith("rueckweg:")]) == 1, "STATE: genau eine rueckweg-Zeile (Pfad und Hash der Anleitung)")
    pr(z.count("angewendet_sha256: BESCHREIBUNG " + NEU) == 1 and len([x for x in z if x.startswith("angewendet_sha256: BESCHREIBUNG ")]) == 1,
       "STATE: angewendet_sha256 BESCHREIBUNG = Hash der 1.8.3-Beschreibung (B2)")
    pr(rd(p["basis"]) == "angewendet_sha256: BESCHREIBUNG " + NEU + "\n", "aktiv/BESCHREIBUNG-BASIS.txt = Hash der 1.8.3-Beschreibung")
    g = [x for x in (rd(D + "/G4.txt") or "").split("\n") if x.strip()]
    pr(bool(g) and g[-1] == "PROFIL OK basis=" + NEU[:12], f"G4.txt: letzte Zeile 'PROFIL OK basis={NEU[:12]}' (war: {g[-1][:60] if g else None!r})")
    # G4 (Schritt g) schreibt nach state-schreiben (f) die Zeile 'angewendet_sha256: BESCHREIBUNG ' in der live STATE neu (alte Zeile weg, neue am Ende). Diese Zeile prüft oben ein eigener Fall (genau einmal, Wert = 1.8.3); der Rest muss gleich STATE-neu.txt sein.
    ohne = lambda b: None if b is None else [x for x in b.decode("utf-8", "replace").split("\n") if not x.startswith("angewendet_sha256: BESCHREIBUNG ")]
    pr(ohne(rdb(D + "/STATE-neu.txt")) is not None and ohne(rdb(D + "/STATE-neu.txt")) == ohne(rdb(p["state"])), "STATE-neu.txt gleich live STATE.txt (ohne die Zeile 'angewendet_sha256: BESCHREIBUNG ', die G4 setzt und die oben einzeln geprüft ist)")
    for f in ("routine-neu.txt", "erinnerung-neu.txt"):
        t = rd(f"{D}/{f}"); pr(t is not None and t.strip() != "" and "kl-cos-de-" not in t, f"{f} vorhanden, kein alter Name kl-cos-de-")
    k = k2(p, B, VERSION)
    pr(k == f"KERN AKTIV de {VERSION}", f"K2 live (VERSION {VERSION}): {k}")
    for n in KERN_SKILLS:
        t = rd(f"{p['P']}/skills/{n}/SKILL.md")
        vs = re.findall(r"VERSION=([0-9]+[.][0-9]+[.][0-9]+)(?![0-9.])", t)
        pr(len(vs) == t.count("VERSION=") and len(vs) >= 1, f"{n}: jede Stelle VERSION= ist x.y.z ohne Punkt/Ziffer direkt danach ({vs})")
        for v in sorted(set(vs)):
            r = k2(p, B, v); pr(r == f"KERN AKTIV de {VERSION}", f"K2 live mit VERSION aus {n}: '{v}' -> {r}")
    pr(not os.path.exists(D + "/STOPP.txt"), "kein STOPP.txt")
    return fertig()

MODI = {"holen": (holen, 2), "vorpruefung": (vorpruefung, 0), "holen-lokal": (holen_lokal, 2), "profil": (profil, 0), "sicherung": (sicherung, 0), "zustand": (zustand, 0),
        "profil-neu": (profil_neu, 0), "state-schreiben": (state_schreiben, 0), "rueckweg-state": (rueckweg_state, 0), "rueckweg-basis": (rueckweg_basis, 0), "nachher": (nachher, 0)}
if __name__ == "__main__":
    try:
        if len(sys.argv) < 3 or sys.argv[1] not in MODI: print(__doc__); sys.exit(2)
        f, n = MODI[sys.argv[1]]
        if len(sys.argv) != 3 + n: print(f"ABBRUCH-ARGUMENTE: {sys.argv[1]} braucht {n} Argumente nach BOTID"); sys.exit(2)
        sys.exit(f(sys.argv[2], *sys.argv[3:]))
    except SystemExit as e:
        if isinstance(e.code, str): print(e.code + "\n\nNICHT BESTANDEN"); sys.exit(1)
        raise
    except Exception as e:
        print(f"FEHLER Ausnahme {type(e).__name__}: {e}\n\nNICHT BESTANDEN"); sys.exit(1)
