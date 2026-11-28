#!/usr/bin/env python3
"""Kind Labs Bruecke 1.7.0 -> 1.8.2 (Entwurf, nur lokal). Stdlib only.
Bringt die 7 geaenderten Skills (update-pruefen, vier Kern-Check-Skills, logo, seele) geprueft auf einen Bot, der noch auf 1.7.0 steht.
Es schreibt NIE Skills, NIE die Profilbeschreibung, loescht nichts. Das Schreiben der Skills macht der Bot mit UpdateSkill nach dem Ja
des Nutzers; danach prueft 'pruefen' Byte fuer Byte. Danach laeuft der vorhandene, getestete Umstieg (Update-Skill 1.8.2, Schritt M).
Befehle: holen | ort | state | sichern | pruefen [--alt [--stand]] [--abgeschrieben]   (alle mit --bot-id UUID und --sprache de|en)
Variante S-1: 'ort' stellt fest, wo die Skills liegen (Zweig bot = nur Bot-Skills, Zweig bib = nur Bibliothek, alles andere = Stopp) und merkt sich den Zweig;
state, sichern und pruefen verlangen --zweig und lehnen jeden Befehl des anderen Zweigs ab.
Ausgabe: je eine OK-Zeile; jede andere Ausgabe (ABBRUCH-..., Traceback, Exit != 0) ist fail closed."""
import hashlib, json, os, re, subprocess, sys, time

COMMIT = "c2382d0d739b7e4e70ffc3f314c4ecd64e280942"
BASIS = "https://raw.githubusercontent.com/kind-labs-bots/vorlagen/" + COMMIT + "/bruecke/"
CURL_PROTO = "=https"
KIND_LABS = "/workspace/kindlabs/"
AGENTEN = "/home/box/agent-data/agents/"
BIBLIOTHEK = "/home/box/agent-data/workflows"
# Beleg fuer "Skill nicht als Bot-Skill vorhanden": der woertliche Fehlertext des Read-Werkzeugs muss so etwas sagen
ORT_FEHLER = re.compile("(not found|no such file|does not exist|doesn't exist|enoent|nicht gefunden|existiert nicht|nicht vorhanden)", re.I)
NEU = "1.8.2"
ALT = "1.7.0"
MAXFILE = "131072"
# je Sprache, in dieser Reihenfolge schreiben (Update-Skill zuerst: sonst meldet K2 ANDERE-VERSION ohne Umstieg)
DATEIEN = json.loads(r'''{"de": [{"alt_beschr_sha": "12c8a4b5dd329e7bf90decf2f68e56dc6e55681da0d1f6eefca85d8dfdb6952e", "alt_rumpf_sha": "cf168d6ecc44c9e0387b64a2c2063bcd960284179b703bfd1f40eab594d454d8", "content_sha": "a71c384bdafac449d7443bafff2bacde1bc873b64f2c7a1891d0b9bfdba66ce7", "description_sha": "12c8a4b5dd329e7bf90decf2f68e56dc6e55681da0d1f6eefca85d8dfdb6952e", "name": "kl-cos-de-update-pruefen", "rumpf_sha": "e8b94e776e352ed386ede8ae6350ac7f4630154b290fd8cb5ef5901b36948b4f"}, {"alt_beschr_sha": "bb610c7d9293f8d64b2f0b2f3b7b9fc8259966d8141031b139f3ae71fc3fbb38", "alt_rumpf_sha": "2495c774f128622a378d6aa02d61e6fa141e7d348d207059fd6143c60db00485", "content_sha": "6317e919823bd51a3529203f4365cc9b0952e88074326636a27930569a982ade", "description_sha": "bb610c7d9293f8d64b2f0b2f3b7b9fc8259966d8141031b139f3ae71fc3fbb38", "name": "kl-cos-de-erste-schritte", "rumpf_sha": "54bb8a91e88a7014f730937502cb3e92d7ccb27dd4e41269a95de958f1dd6650"}, {"alt_beschr_sha": "4105a3aa28babdc632414703147063a2c656e65d3f4330142ae7eedcfd1204a4", "alt_rumpf_sha": "6dcb40251887abbbe108fd9912ee7fc8d741e46d6629b8a63b73af0bfa78bb8d", "content_sha": "1cb930521f837c925cb239d03598be5e2bdae5140ed1bbe52fe9f6f87516e034", "description_sha": "4105a3aa28babdc632414703147063a2c656e65d3f4330142ae7eedcfd1204a4", "name": "kl-cos-de-bereichs-landkarte", "rumpf_sha": "1cb930521f837c925cb239d03598be5e2bdae5140ed1bbe52fe9f6f87516e034"}, {"alt_beschr_sha": "bf2cec14b45e001e522c11be005fe2954b36c6b3db5acdbcbf13f437d2f73265", "alt_rumpf_sha": "2c1d93b2305a0512823727bb1cec4ea49e3ad64a6de54e63c0d570754ca7690a", "content_sha": "9648bbc69db0308eee44e0bce8e3a9352c48d5b7cabe904bde61b4910eba04fa", "description_sha": "bf2cec14b45e001e522c11be005fe2954b36c6b3db5acdbcbf13f437d2f73265", "name": "kl-cos-de-katalog", "rumpf_sha": "9648bbc69db0308eee44e0bce8e3a9352c48d5b7cabe904bde61b4910eba04fa"}, {"alt_beschr_sha": "fc01b25c99651adfa22344257509c5659fc61c2df6b397cff00cc8d435086672", "alt_rumpf_sha": "0c235dd3bc23ae1ccabe350af8a8c06b033c1fdde936741bde87cafc37058109", "content_sha": "e50c17474acd4f30ae37b32e3d5187619e7d7e83e7ee06f1366a9f4b170d6fbb", "description_sha": "fc01b25c99651adfa22344257509c5659fc61c2df6b397cff00cc8d435086672", "name": "kl-cos-de-morgen-briefing", "rumpf_sha": "e50c17474acd4f30ae37b32e3d5187619e7d7e83e7ee06f1366a9f4b170d6fbb"}, {"alt_beschr_sha": null, "alt_rumpf_sha": null, "content_sha": "fcf7011d7791358005c48cfe43152c820e64f3afc93c1f62def62c66669980d5", "description_sha": "dd107d0b72516941cc3dccbb837c14cb942a148c86f3e125c35dd2cc3253f570", "name": "kl-cos-de-logo-vorschlag", "rumpf_sha": "17511186b6ca635d8c1cbc7fdeac90058433c83eeec599bde03d63ee35710989"}, {"alt_beschr_sha": null, "alt_rumpf_sha": null, "content_sha": "935b56fee7803417a9c9fd76ceb54153a1489bfd622083664f3bb5bd2ced0ec2", "description_sha": "53029a446daf64cd18c0bd2f8642f18652a8e1e7da978ec3652b0f118bd17820", "name": "kl-cos-de-seele-pruefen", "rumpf_sha": "7693122929451d68eeccc0fcdd0642515d061c2598cb27c170987b3ee91b2da1"}], "en": [{"alt_beschr_sha": "12c8a4b5dd329e7bf90decf2f68e56dc6e55681da0d1f6eefca85d8dfdb6952e", "alt_rumpf_sha": "cf168d6ecc44c9e0387b64a2c2063bcd960284179b703bfd1f40eab594d454d8", "content_sha": "a71c384bdafac449d7443bafff2bacde1bc873b64f2c7a1891d0b9bfdba66ce7", "description_sha": "12c8a4b5dd329e7bf90decf2f68e56dc6e55681da0d1f6eefca85d8dfdb6952e", "name": "kl-cos-en-update-check", "rumpf_sha": "e8b94e776e352ed386ede8ae6350ac7f4630154b290fd8cb5ef5901b36948b4f"}, {"alt_beschr_sha": "6151f35653c46869bd46adcfbc20d91d280a3327e87e79609632888466eebb85", "alt_rumpf_sha": "a55a8229cdcfa915c1d84c719b9fc669ed7f925d6b723ace2f8e5e09f45fa15a", "content_sha": "825395f90a52ddb200e298f9112c7b16a133ac9b945db62eb71e11e7f63e2ecf", "description_sha": "6151f35653c46869bd46adcfbc20d91d280a3327e87e79609632888466eebb85", "name": "kl-cos-en-getting-started", "rumpf_sha": "5600e2222e11ebe808cc83e5c7a23ae31cb0e952925694245bf5f177c05f257f"}, {"alt_beschr_sha": "771211adb74e5383bc5f0b09d5fc0a320869e214be6a02e522198876417a8653", "alt_rumpf_sha": "e31add02a64b372a38a6595aba58126203f90f54b8c7f4826af3ee19f78d3226", "content_sha": "7bd25829f1e8ba5c04f9d3d788ed06bd63416aaa33b26109b7c490662ad5eb8b", "description_sha": "771211adb74e5383bc5f0b09d5fc0a320869e214be6a02e522198876417a8653", "name": "kl-cos-en-area-map", "rumpf_sha": "7bd25829f1e8ba5c04f9d3d788ed06bd63416aaa33b26109b7c490662ad5eb8b"}, {"alt_beschr_sha": "0da7f6625999008dbdb22da683350abbcac9b7d7f5e896053c51a12f6e9c202d", "alt_rumpf_sha": "27dd5588d953237b0b9efa24320b84e0a2f8194e2bdafe24e8501452849f3922", "content_sha": "ca17a46176db8921263c2f5919de0a3d36850e2ae8da681e0d1d0dc821454fd4", "description_sha": "0da7f6625999008dbdb22da683350abbcac9b7d7f5e896053c51a12f6e9c202d", "name": "kl-cos-en-catalog", "rumpf_sha": "ca17a46176db8921263c2f5919de0a3d36850e2ae8da681e0d1d0dc821454fd4"}, {"alt_beschr_sha": "f896f311b589c86da20ac76e9db8201a9a4ee48bf62d36bbc2b195557d6bd49c", "alt_rumpf_sha": "06a3e455deb7917d1cf0a510af301ccc7c04fdf38ae93deda47bcc3d94f97cc9", "content_sha": "b7293186387841a46634b1b5bf464d2380587442d950d8207a00076e88a12331", "description_sha": "f896f311b589c86da20ac76e9db8201a9a4ee48bf62d36bbc2b195557d6bd49c", "name": "kl-cos-en-morning-briefing", "rumpf_sha": "b7293186387841a46634b1b5bf464d2380587442d950d8207a00076e88a12331"}, {"alt_beschr_sha": null, "alt_rumpf_sha": null, "content_sha": "9c5272e41f40390da59acfae094455d378a7e067f53f42235b48b15a45f70459", "description_sha": "6d195066ff69db8cbeb101626af840edb51512425e18e380be54601811fb36ac", "name": "kl-cos-en-logo-proposal", "rumpf_sha": "82f4e853e5afbfde839a32efa578fdb203580c6ac0307b9a2a53bc5218dc47a0"}, {"alt_beschr_sha": null, "alt_rumpf_sha": null, "content_sha": "c60bbc694ef7309615e1473643f738f6e7e04697e6bddd034a8380c9a8e7d8e0", "description_sha": "edd630c99d60c0ddacf08de6fa9b95908b44df20b486a51cd634fda8ef0f090e", "name": "kl-cos-en-soul-check", "rumpf_sha": "622e97d158eeb9140a93ed30aebee8356d0407295228d181ad61612b1bfcdfa7"}]}''')
# sha256 (getrimmt) der beiden ausgelieferten 1.7.0-Grundprompts je Sprache: damit sieht man, ob die Beschreibung noch dem Original entspricht
BESCH = json.loads(r'''{"de": ["66bae99ca090f26fff13db3ef083d39759226e9ceda9b7ca5d6963cf041a6ed7", "721d07ee049328afd2cd608f572a3800d4fe123f3fdce3a0fc19efdf565c2e35"], "en": ["4891b4e1f150f1df9a7efd8370e9b1caccc435572fc0e490af8a796b6bf083ba", "6dee66b3a02b9e60acead56cd831d0e975a9cceedd71f20da73e8b3bed7bfb9b"]}''')


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()


def rumpf(t):
    """Text ohne fuehrende YAML-Frontmatter-Bloecke, ohne Rand-Whitespace und ohne CRLF."""
    t = t.replace("\r\n", "\n")
    while t.startswith("---\n"):
        i = t.find("\n---\n", 3)
        if i < 0:
            break
        t = t[i + 5:]
    return t.strip()


def bot_ok(b):
    return bool(re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", b or ""))


def args_lesen(a):
    d = {"skills_ordner": []}
    i = 0
    while i < len(a):
        k = a[i]
        if k in ("--bot-id", "--sprache", "--skills-ordner", "--zweig", "--tabelle", "--erlaubt") and i + 1 < len(a):
            if k == "--skills-ordner":
                d["skills_ordner"].append(a[i + 1])
            else:
                d[k[2:].replace("-", "_")] = a[i + 1]
            i += 2
        elif k in ("--alt", "--abgeschrieben", "--stand", "--zeige"):
            d[k[2:]] = True
            i += 1
        else:
            sys.exit("ABBRUCH-AUFRUF " + k)
    if not bot_ok(d.get("bot_id")):
        sys.exit("ABBRUCH-BOTID")
    if d.get("sprache") not in DATEIEN:
        sys.exit("ABBRUCH-SPRACHE")
    if d.get("zweig") not in (None, "bot", "bib"):
        sys.exit("ABBRUCH-AUFRUF --zweig bot|bib")
    if d.get("erlaubt") not in (None, "bot", "bib", "beide"):
        sys.exit("ABBRUCH-AUFRUF --erlaubt bot|bib|beide")
    d["skills_ordner_angegeben"] = bool(d["skills_ordner"])
    if not d["skills_ordner"]:
        d["skills_ordner"] = [BIBLIOTHEK]
    return d


# je Befehl erlaubte Schalter (alles andere: ABBRUCH-AUFRUF, damit Schalter des einen Befehls nie still bei einem anderen landen)
ERLAUBT = {"holen": set(), "ort": {"zweig", "tabelle", "erlaubt", "zeige", "skills_ordner"}, "state": {"zweig"},
           "sichern": {"zweig", "skills_ordner", "abgeschrieben"}, "pruefen": {"zweig", "skills_ordner", "abgeschrieben", "alt", "stand"}}


def args_pruefen(cmd, d):
    for k in ("zweig", "tabelle", "erlaubt", "zeige", "abgeschrieben", "alt", "stand"):
        if d.get(k) and k not in ERLAUBT[cmd]:
            sys.exit("ABBRUCH-AUFRUF --%s gilt nicht fuer %s" % (k, cmd))
    if d["skills_ordner_angegeben"] and "skills_ordner" not in ERLAUBT[cmd]:
        sys.exit("ABBRUCH-AUFRUF --skills-ordner gilt nicht fuer " + cmd)
    if d.get("stand") and not d.get("alt"):
        sys.exit("ABBRUCH-AUFRUF --stand nur mit --alt")


def atomar(p, t):
    x = p + ".tmp-" + str(os.getpid())
    open(x, "w", encoding="utf-8").write(t)
    os.replace(x, p)


def holen(d):
    B, L = d["bot_id"], d["sprache"]
    Z = KIND_LABS + B + "/bruecke-" + NEU
    dat = DATEIEN[L]
    erw = {}
    for s in dat:
        erw[s["name"] + ".content.txt"] = s["content_sha"]
        erw[s["name"] + ".description.txt"] = s["description_sha"]
    if os.path.isdir(Z):
        for f, h in erw.items():
            p = Z + "/" + f
            if not (os.path.isfile(p) and sha(open(p, "rb").read()) == h):
                sys.exit("ABBRUCH-VORHANDEN_ABWEICHEND " + f)
        print("BRUECKE HOLEN SCHON DA dateien=%d skills=%d pfad=%s" % (len(erw), len(dat), Z))
        return
    os.makedirs(KIND_LABS + B, exist_ok=True)
    T = Z + ".tmp-" + str(os.getpid())
    os.makedirs(T)
    for f, h in erw.items():
        p = T + "/" + f
        r = subprocess.run(["curl", "-sS", "--proto", CURL_PROTO, "--max-redirs", "0", "--connect-timeout", "10", "--max-time", "60",
                            "--max-filesize", MAXFILE, "-o", p, "-w", "%{http_code}", BASIS + L + "/" + f], capture_output=True, text=True)
        if not (r.returncode == 0 and r.stdout == "200"):
            sys.exit("ABBRUCH-NETZ %s curl=%s http=%s (nichts abgelegt, Rest in %s)" % (f, r.returncode, r.stdout, T))
        if sha(open(p, "rb").read()) != h:
            sys.exit("ABBRUCH-HASH %s (nichts abgelegt, Rest in %s)" % (f, T))
        os.chmod(p, 0o644)
    os.rename(T, Z)
    print("BRUECKE HOLEN OK dateien=%d skills=%d pfad=%s" % (len(erw), len(dat), Z))
    for s in dat:
        print("SKILL %s bytes=%d" % (s["name"], os.path.getsize(Z + "/" + s["name"] + ".content.txt")))


def profil_text(B):
    try:
        t = json.load(open(AGENTEN + B + "/profile.json", encoding="utf-8")).get("description")
    except Exception:
        return None
    return t if isinstance(t, str) else None


def kern_marke(B, L):
    t = profil_text(B)
    if t is None:
        return None
    w = "ausgeliefert" if L == "de" else "shipped"
    m = re.findall("[(]chief-of-staff / " + L + " / " + w + ": ([0-9]+[.][0-9]+[.][0-9]+)[)]", t.replace("\r\n", "\n").lstrip())
    return m[0] if len(m) == 1 else None


def ort_datei(B):
    return KIND_LABS + B + "/bruecke-ort.txt"


def ort_lesen(B):
    """Gemerkter Befund aus 'ort': (zweig, [ordner der Bibliothek])."""
    p = ort_datei(B)
    if not os.path.isfile(p):
        sys.exit("ABBRUCH-ORT_FEHLT (erst Schritt 1: 'ort' mit der Tabelle; ohne festgestellten Ort laeuft kein state, sichern oder pruefen)")
    z, o = None, []
    for x in open(p, encoding="utf-8").read().split("\n"):
        if x.startswith("zweig="):
            z = x[6:]
        elif x.startswith("ordner="):
            o.append(x[7:])
    if z not in ("bot", "bib"):
        sys.exit("ABBRUCH-ORT_KAPUTT")
    return z, o


def norm_pfad(x):
    return os.path.normpath(os.path.abspath(x))


def unter(x, wurzel):
    x, w = norm_pfad(x), norm_pfad(wurzel)
    return x == w or x.startswith(w + os.sep)


def zweig_gate(d, cmd):
    """Jeder Befehl nennt seinen Zweig; er muss zu dem passen, den 'ort' festgestellt hat. Befehle des anderen Zweigs werden abgelehnt."""
    B = d["bot_id"]
    if d.get("zweig") not in ("bot", "bib"):
        sys.exit("ABBRUCH-ZWEIG fehlt (--zweig bot|bib, so wie 'ort' ihn gemeldet hat)")
    z, ordner = ort_lesen(B)
    if z != d["zweig"]:
        sys.exit("ABBRUCH-ZWEIG_PASST_NICHT befehl=%s zweig=%s festgestellt=%s (nichts geaendert; an Josef melden)" % (cmd, d["zweig"], z))
    if cmd == "state":
        return
    R = KIND_LABS + B + "/"
    ab = bool(d.get("abgeschrieben"))
    if z == "bot":
        if not ab:
            sys.exit("ABBRUCH-ZWEIG_BOT_BRAUCHT_ABSCHRIFT (Bot-Skills sieht Shell nicht: nur Abschrift mit --abgeschrieben, nie Byte-Beweis)")
        soll = R + ("bot-skills-alt" if cmd == "sichern" else "rueckgelesen")
        if [norm_pfad(o) for o in d["skills_ordner"]] != [norm_pfad(soll)]:
            sys.exit("ABBRUCH-ZWEIG_ORDNER im Zweig bot nur --skills-ordner " + soll)
    else:
        if ab:
            sys.exit("ABBRUCH-ZWEIG_BIB_KENNT_KEINE_ABSCHRIFT (im Zweig bib liegen die Skills als Dateien: Byte-Pruefung, kein --abgeschrieben)")
        erl = [norm_pfad(o) for o in ordner]
        for o in d["skills_ordner"]:
            if unter(o, KIND_LABS):
                sys.exit("ABBRUCH-ZWEIG_ORDNER im Zweig bib kein Ordner unter " + KIND_LABS + " (das waere eine Abschrift)")
            if norm_pfad(o) not in erl:
                sys.exit("ABBRUCH-ZWEIG_ORDNER %s gehoert nicht zu den Ordnern, die 'ort' geprueft hat" % o)


def ort(d):
    """Schritt 1: feste Tabelle 7 Namen x 2 Orte. Bot-Spalte (Read am Bot-Skill-Pfad: sha256 der Abschrift oder woertlicher Fehler) kommt als Datei vom Bot;
    Bibliotheks-Spalte liest dieses Skript selbst (Datei da: sha256, sonst fehlt). Zweig bot = die 5 bestehenden nur als Bot-Skill, die 2 neuen nirgends.
    Zweig bib = die 5 nur in der Bibliothek, die 2 neuen nirgends. Alles andere (auch unklar, Zweitkopie, fehlender Beleg) = Stopp ohne Aenderung."""
    B, L = d["bot_id"], d["sprache"]
    O = ort_datei(B)
    if d.get("erlaubt") is None and not d.get("zeige"):
        sys.exit("ABBRUCH-AUFRUF --erlaubt bot|bib|beide")
    if d.get("zeige") or os.path.isfile(O):
        z, ordner = ort_lesen(B)
        if d.get("zeige"):
            print("BRUECKE ORT zweig=%s" % z)
            return
        if d.get("zweig") != z:
            sys.exit("ABBRUCH-ZWEIG_PASST_NICHT zweig=%s festgestellt=%s (nichts geaendert)" % (d.get("zweig"), z))
        if d["erlaubt"] not in ("beide", z):
            sys.exit("ABBRUCH-ZWEIG_NICHT_FREIGEGEBEN festgestellt=%s freigegeben=%s: bitte bei Josef melden (nichts geaendert)" % (z, d["erlaubt"]))
        print("BRUECKE ORT SCHON zweig=" + z)
        return
    if d.get("zweig") not in ("bot", "bib") or not d.get("tabelle"):
        sys.exit("ABBRUCH-AUFRUF --zweig und --tabelle")
    if not os.path.isfile(d["tabelle"]):
        sys.exit("ABBRUCH-TABELLE_FEHLT " + d["tabelle"])
    namen = [s["name"] for s in DATEIEN[L]]
    alt = [s["name"] for s in DATEIEN[L] if s.get("alt_rumpf_sha")]
    bot = {}
    for z in open(d["tabelle"], encoding="utf-8").read().split("\n"):
        if not z.strip():
            continue
        t = z.split("|")
        if len(t) != 3 or t[0] not in namen or t[1] not in ("da", "nicht-da") or t[0] in bot:
            sys.exit("ABBRUCH-TABELLE_ZEILE %s (erwartet NAME|da|sha256 oder NAME|nicht-da|woertlicher Fehlertext, jeder der 7 Namen genau einmal)" % z[:80])
        bot[t[0]] = (t[1], t[2].strip())
    if sorted(bot) != sorted(namen):
        sys.exit("ABBRUCH-TABELLE_UNVOLLSTAENDIG fehlt=%s (7 Namen x Bot-Spalte, jede Zelle mit Beleg)" % " ".join(sorted(set(namen) - set(bot))))
    ab = KIND_LABS + B + "/bot-skills-alt/"
    zellen = {}
    for n in namen:
        st, beleg = bot[n]
        pa = ab + n + "/SKILL.md"
        if st == "da":
            if n in alt:
                if not re.fullmatch("[0-9a-f]{64}", beleg):
                    sys.exit("ABBRUCH-TABELLE_BELEG %s bot=da ohne sha256 der Abschrift" % n)
                if not os.path.isfile(pa) or sha(open(pa, "rb").read()) != beleg:
                    sys.exit("ABBRUCH-TABELLE_BELEG %s bot=da: sha256 passt nicht zur Abschrift %s" % (n, pa))
        else:
            if not ORT_FEHLER.search(beleg) or len(beleg) < 8 or len(beleg) > 400:
                sys.exit("ABBRUCH-TABELLE_BELEG %s bot=nicht-da ohne woertlichen Fehlertext des Read-Werkzeugs (Katalog oder Modellwissen zaehlt nicht)" % n)
            if os.path.exists(pa):
                sys.exit("ABBRUCH-TABELLE_BELEG %s bot=nicht-da, aber es liegt eine Abschrift in %s" % (n, pa))
        ps = finde_alle(d["skills_ordner"], n)
        zellen[n] = (st, "da" if ps else "nicht-da", len(ps), sha(open(ps[0], "rb").read()) if ps else "-")
    for n in namen:
        b_, l_, k_, h_ = zellen[n]
        print("ORT-ZELLE %s bot=%s bib=%s%s" % (n, b_, l_, " bib-sha256=" + h_ if l_ == "da" else ""))
    ist = None
    if all(zellen[n][2] <= 1 for n in namen):
        if all(zellen[n][:2] == ("da", "nicht-da") for n in alt) and all(zellen[n][:2] == ("nicht-da", "nicht-da") for n in namen if n not in alt):
            ist = "bot"
        elif all(zellen[n][:2] == ("nicht-da", "da") for n in alt) and all(zellen[n][:2] == ("nicht-da", "nicht-da") for n in namen if n not in alt):
            ist = "bib"
    if ist is None:
        sys.exit("ABBRUCH-ORT_UNKLAR (weder alle 5 nur als Bot-Skill noch alle 5 nur in der Bibliothek, oder einer der 2 neuen Namen liegt schon irgendwo, oder eine Zweitkopie): "
                 "Stopp, nichts geaendert, dem Nutzer die Tabelle zeigen")
    if d["zweig"] != ist:
        sys.exit("ABBRUCH-ZWEIG_PASST_NICHT gemeldet=%s tabelle-ergibt=%s (nichts geaendert)" % (d["zweig"], ist))
    if d["erlaubt"] not in ("beide", ist):
        sys.exit("ABBRUCH-ZWEIG_NICHT_FREIGEGEBEN festgestellt=%s freigegeben=%s: bitte bei Josef melden (nichts geaendert)" % (ist, d["erlaubt"]))
    os.makedirs(KIND_LABS + B, exist_ok=True)
    atomar(O, "zweig=%s\ntabelle=%s\n%s\n" % (ist, sha(open(d["tabelle"], "rb").read()),
                                               "\n".join("ordner=" + norm_pfad(o) for o in d["skills_ordner"])))
    print("BRUECKE ORT OK zweig=%s alt-skills=%d neu-nirgends=%d" % (ist, len(alt), len(namen) - len(alt)))


def state(d):
    B, L = d["bot_id"], d["sprache"]
    R = KIND_LABS + B
    S = R + "/aktiv/STATE.txt"
    if os.path.isfile(S):
        z = [x[9:].strip() for x in open(S, encoding="utf-8").read().split("\n") if x.startswith("version: ")]
        if len(z) != 1:
            sys.exit("ABBRUCH-STATE_VERSION")
        print("BRUECKE STATE VORHANDEN version=" + z[0])
        return
    m = kern_marke(B, L)
    if m != ALT:
        sys.exit("ABBRUCH-STATE_FRAGEN kern-marke=%s (nur %s wird ohne Rueckfrage angelegt)" % (m, ALT))
    A = R + "/aktiv"
    if (os.path.isdir(A) and any(os.path.isfile(A + "/" + x) for x in os.listdir(A))) or os.path.exists(R + "/versionen"):
        sys.exit("ABBRUCH-STATE_FRAGEN aktiv-oder-versionen-vorhanden (Kern-Regel Rechner-Reset: Nutzer fragen)")
    os.makedirs(A, exist_ok=True)
    jetzt = time.strftime("%Y-%m-%d %H:%M")
    atomar(S, "vorlage: chief-of-staff\nsprache: %s\nversion: %s\neingespielt: ausgeliefert %s (Erstanlage %s, keine Blöcke eingespielt)\n"
              "letzte_pruefung:\nfehlversuche_in_folge: 0\nfehlerhinweis_gegeben: nein\nupdate_hinweise_optout: nein\n" % (L, ALT, ALT, jetzt))
    print("BRUECKE STATE ANGELEGT version=" + ALT)


def norm(s):
    return " ".join(s.split())


def fm_lesen(block):
    """Minimaler YAML-Leser fuer Frontmatter (name, description): Klartext, Anfuehrungszeichen, Blockskalare > und |."""
    d, z, i = {}, block.split("\n"), 0
    while i < len(z):
        m = re.match(r"([A-Za-z_-]+):[ ]*(.*)$", z[i]) if not z[i].startswith(" ") else None
        i += 1
        if not m:
            continue
        k, v = m.group(1), m.group(2)
        block = v[:1] in (">", "|")
        teile = [] if block else [v]
        while i < len(z) and (z[i].startswith(" ") or (z[i] == "" and block)):
            teile.append(z[i].strip())
            i += 1
        v = norm(" ".join(teile))
        if not block and len(v) >= 2 and v[0] in ("'", '"') and v[-1] == v[0]:
            v = v[1:-1].replace("''", "'") if v[0] == "'" else v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        d[k] = norm(v)
    return d


def fm_bloecke(t):
    t, out = t.replace("\r\n", "\n"), []
    while t.startswith("---\n"):
        i = t.find("\n---\n", 3)
        if i < 0:
            break
        out.append(fm_lesen(t[4:i]))
        t = t[i + 5:]
    return out


def kopf_doppelt(text):
    """True, wenn nach dem (hoechstens einen) Kopf des Werkzeugs noch ein '---'-Kopf folgt (auch ungeschlossen) oder der Text ohne Kopf mit '---' beginnt."""
    t = text.replace("\r\n", "\n")
    if t.startswith("---\n"):
        i = t.find("\n---\n", 3)
        if i >= 0:
            t = t[i + 5:]
    r = t.lstrip()
    return r.startswith("---\n") or r.rstrip() == "---"


def beschr_ok(text, soll, name):
    """Beschreibung getrennt vergleichen: der erste Frontmatter-Block (vom Host geschrieben) muss description (und, falls da, name) tragen."""
    b = fm_bloecke(text)
    return bool(b) and b[0].get("description") == norm(soll) and b[0].get("name", name) == name


def finde_alle(ordner, name):
    gef = []
    for o in ordner:
        p = o + "/" + name + "/SKILL.md"
        if os.path.isfile(p) and os.path.realpath(p) not in [os.path.realpath(x) for x in gef]:
            gef.append(p)
    return gef


def lies(p):
    return open(p, encoding="utf-8", errors="replace").read()


def aktiv_liste(B):
    """Dateien in aktiv/ (relativer Pfad + sha256), sortiert: Stand vor der Bruecke, fuer den Byte-Vergleich nach dem Rueckweg."""
    A = KIND_LABS + B + "/aktiv"
    z = []
    for r, _, fs in os.walk(A):
        for f in fs:
            p = r + "/" + f
            z.append("%s %s" % (os.path.relpath(p, A), sha(open(p, "rb").read())))
    return "\n".join(sorted(z)) + ("\n" if z else "")


def stand_vergleich(V, B):
    """pruefen --alt --stand: aktiv/ und Profilbeschreibung jetzt gegen den Stand vor der Bruecke (Liste bzw. Text aus der Sicherung). Rueckgabe: Zahl der Abweichungen."""
    idx = lies(V + "/INDEX.txt").split("\n")
    a = [z[6:] for z in idx if z.startswith("aktiv=")]
    pf = V + "/aktiv-vor-bruecke.txt"
    if len(a) != 1 or not os.path.isfile(pf):
        sys.exit("ABBRUCH-STAND_NICHT_GESICHERT (die Sicherung hat keine aktiv-Liste; --stand nicht moeglich)")
    soll = lies(pf)
    if sha(soll) != a[0]:
        sys.exit("ABBRUCH-SICHERUNG_VERAENDERT aktiv-vor-bruecke.txt (sha256 passt nicht zum INDEX)")
    ist = aktiv_liste(B)
    n = 0
    if ist == soll:
        print("AKTIV wie-vor-der-bruecke=ja dateien=%d" % len([x for x in soll.split("\n") if x]))
    else:
        s_, i_ = set(soll.split("\n")) - {""}, set(ist.split("\n")) - {""}
        for x in sorted(s_ ^ i_)[:6]:
            print("AKTIV ABWEICHUNG %s %s" % ("nur-vorher" if x in s_ else "nur-jetzt", x.split(" ")[0]))
        n += len(s_ ^ i_)
    bs = [z[17:] for z in idx if z.startswith("beschreibung-sha=")]
    pb = V + "/beschreibung-vorher.txt"
    if not bs or not os.path.isfile(pb):
        print("BESCHREIBUNG vor-der-bruecke=nicht-gesichert (nicht pruefbar)")
    else:
        bt = lies(pb)
        if sha(bt) != bs[0]:
            sys.exit("ABBRUCH-SICHERUNG_VERAENDERT beschreibung-vorher.txt (sha256 passt nicht zum INDEX)")
        pt = profil_text(B)
        if pt is None:
            print("BESCHREIBUNG ABWEICHUNG profil-nicht-lesbar")
            n += 1
        elif pt.replace("\r\n", "\n").strip() == bt.replace("\r\n", "\n").strip():
            print("BESCHREIBUNG wie-vor-der-bruecke=ja")
        else:
            print("BESCHREIBUNG ABWEICHUNG (Profilbeschreibung ist nicht der Text von vor der Bruecke)")
            n += 1
    return n


def sichern(d):
    B, L = d["bot_id"], d["sprache"]
    V = KIND_LABS + B + "/bruecke-vor-" + NEU
    q = "abgeschrieben-unbelegt" if d.get("abgeschrieben") else "ordner"
    if os.path.isdir(V):
        if not os.path.isfile(V + "/INDEX.txt"):
            sys.exit("ABBRUCH-SICHERUNG_UNVOLLSTAENDIG")
        print("BRUECKE SCHON GESICHERT pfad=" + V)
        return
    # alles pruefen, bevor irgendetwas geschrieben wird
    funde, fehlen = {}, []
    for s in DATEIEN[L]:
        ps = finde_alle(d["skills_ordner"], s["name"])
        if len(ps) > 1:
            sys.exit("ABBRUCH-DOPPELT_GEFUNDEN %s in %s (nichts gesichert, nichts geaendert; zweite Kopie erst klaeren)" % (s["name"], " und ".join(os.path.dirname(os.path.dirname(x)) for x in ps)))
        if ps and os.path.getsize(ps[0]) == 0:
            sys.exit("ABBRUCH-SKILL_LEER " + s["name"])
        if ps:
            funde[s["name"]] = ps[0]
        elif s.get("alt_rumpf_sha"):
            fehlen.append(s["name"])
    if fehlen:
        sys.exit("ABBRUCH-SKILL_NICHT_GEFUNDEN %s (fehlt=%d von %d, die bei %s da sein muessen; nichts gesichert, nichts geaendert)"
                 % (" ".join(fehlen), len(fehlen), sum(1 for s in DATEIEN[L] if s.get("alt_rumpf_sha")), ALT))
    os.makedirs(KIND_LABS + B, exist_ok=True)
    T = V + ".tmp-" + str(os.getpid())
    os.makedirs(T)
    idx, vorh, fehlt, geaendert, bgeaendert = ["quelle=" + q], 0, 0, 0, 0
    for s in DATEIEN[L]:
        p = funde.get(s["name"])
        if p is None:
            fehlt += 1
            idx.append("%s fehlt" % s["name"])
            print("SKILL %s alt=fehlt" % s["name"])
            continue
        b = open(p, "rb").read()
        open(T + "/" + s["name"] + ".SKILL.md", "wb").write(b)
        text = b.decode("utf-8", "replace")
        c = rumpf(text)
        cb = (c + "\n").encode("utf-8") if c else b""
        open(T + "/" + s["name"] + ".content.txt", "wb").write(cb)
        fb = fm_bloecke(text)
        desc = fb[0]["description"] if fb and fb[0].get("description") else None
        if desc is not None:
            db = (desc + "\n").encode("utf-8")
            open(T + "/" + s["name"] + ".description.txt", "wb").write(db)
            dh = sha(db)
        else:
            dh = "fehlt"
        vorh += 1
        w, bw1 = "-", "-"
        if s.get("alt_rumpf_sha"):
            w = "ja" if sha(c) == s["alt_rumpf_sha"] else "nein"
            geaendert += (w == "nein")
            if s.get("alt_beschr_sha") and desc is not None:
                bw1 = "ja" if sha(norm(desc)) == s["alt_beschr_sha"] else "nein"
            else:
                bw1 = "unbekannt"
            bgeaendert += (bw1 == "nein")
        idx.append("%s %s ordner=%s wie-%s=%s skill-beschreibung-wie-%s=%s content=%s description=%s" % (s["name"], sha(b), os.path.dirname(os.path.dirname(p)), ALT, w, ALT, bw1, sha(cb), dh))
        print("SKILL %s alt=vorhanden wie-%s=%s skill-beschreibung-wie-%s=%s" % (s["name"], ALT, w, ALT, bw1))
    bd = profil_text(B)
    if bd is None:
        bw = "unbekannt"
    else:
        atomar(T + "/beschreibung-vorher.txt", bd)
        idx.append("beschreibung-sha=" + sha(bd))
        bw = "ja" if sha(bd.replace("\r\n", "\n").strip()) in BESCH[L] else "nein"
    idx.append("beschreibung wie-%s=%s" % (ALT, bw))
    print("BESCHREIBUNG wie-%s=%s" % (ALT, bw))
    SP = KIND_LABS + B + "/aktiv/STATE.txt"
    if os.path.isfile(SP):
        sb = open(SP, "rb").read()
        open(T + "/STATE-vor-bruecke.txt", "wb").write(sb)
        idx.append("state=" + sha(sb))
        print("STATE gesichert=ja")
    else:
        idx.append("state=fehlt")
        print("STATE gesichert=nein (es gab keine STATE.txt)")
    al = aktiv_liste(B)
    atomar(T + "/aktiv-vor-bruecke.txt", al)
    idx.append("aktiv=" + sha(al))
    print("AKTIV gesichert dateien=%d" % len([x for x in al.split("\n") if x]))
    atomar(T + "/INDEX.txt", "\n".join(idx) + "\n")
    os.rename(T, V)
    print("BRUECKE GESICHERT%s vorhanden=%d fehlt=%d vom-nutzer-geaendert=%d beschreibung-wie-%s=%s quelle=%s pfad=%s skill-beschreibung-geaendert=%d"
          % ("-UNBELEGT" if q != "ordner" else "", vorh, fehlt, geaendert, ALT, bw, q, V, bgeaendert))


def index_lesen(V, L):
    """INDEX der Sicherung lesen und gegen die Sicherungsdateien pruefen. Rueckgabe: (quelle, {name: sha})."""
    pi = V + "/INDEX.txt"
    if not os.path.isfile(pi):
        sys.exit("BRUECKE ZURUECK KEINE_SICHERUNG")
    quelle, vorh, st = "ordner", {}, "fehlt"
    for z in lies(pi).split("\n"):
        t = z.split()
        if not t:
            continue
        if t[0].startswith("quelle="):
            quelle = t[0][7:]
        elif t[0].startswith("state="):
            st = t[0][6:]
        elif len(t) >= 2 and re.fullmatch("[0-9a-f]{64}", t[1]):
            vorh[t[0]] = t[1]
    pflicht = [s["name"] for s in DATEIEN[L] if s.get("alt_rumpf_sha")]
    for n in pflicht:
        if n not in vorh:
            sys.exit("ABBRUCH-SICHERUNG_UNVOLLSTAENDIG %s steht nicht im INDEX (Sicherung ohne alle %d Pflicht-Skills ist keine Sicherung)" % (n, len(pflicht)))
    zeilen = {}
    for z in lies(pi).split("\n"):
        t = z.split()
        if t and t[0] in vorh and len(t) >= 2 and re.fullmatch("[0-9a-f]{64}", t[1]):
            zeilen[t[0]] = z
    for n, h in vorh.items():
        p = V + "/" + n + ".SKILL.md"
        if not os.path.isfile(p):
            sys.exit("ABBRUCH-SICHERUNG_UNVOLLSTAENDIG %s fehlt in der Sicherung" % n)
        raw = open(p, "rb").read()
        if sha(raw) != h:
            sys.exit("ABBRUCH-SICHERUNG_VERAENDERT %s (sha256 passt nicht zum INDEX)" % n)
        z = zeilen.get(n, "")
        cm = re.search(r"\bcontent=([0-9a-f]{64}|fehlt)\b", z)
        dm = re.search(r"\bdescription=([0-9a-f]{64}|fehlt)\b", z)
        if not cm or not dm:
            sys.exit("ABBRUCH-SICHERUNG_UNVOLLSTAENDIG %s ohne content=/description= im INDEX (Sicherung ohne Rumpf-Dateien)" % n)
        pc, pd = V + "/" + n + ".content.txt", V + "/" + n + ".description.txt"
        if not os.path.isfile(pc):
            sys.exit("ABBRUCH-SICHERUNG_UNVOLLSTAENDIG %s.content.txt fehlt in der Sicherung" % n)
        cb = open(pc, "rb").read()
        if sha(cb) != cm.group(1):
            sys.exit("ABBRUCH-SICHERUNG_VERAENDERT %s.content.txt (sha256 passt nicht zum INDEX)" % n)
        if rumpf(cb.decode("utf-8", "replace")) != rumpf(raw.decode("utf-8", "replace")):
            sys.exit("ABBRUCH-SICHERUNG_VERAENDERT %s.content.txt (passt nicht zum Rumpf von %s.SKILL.md)" % (n, n))
        if dm.group(1) == "fehlt":
            if os.path.isfile(pd):
                sys.exit("ABBRUCH-SICHERUNG_VERAENDERT %s.description.txt (INDEX sagt fehlt)" % n)
        else:
            if not os.path.isfile(pd):
                sys.exit("ABBRUCH-SICHERUNG_UNVOLLSTAENDIG %s.description.txt fehlt in der Sicherung" % n)
            if sha(open(pd, "rb").read()) != dm.group(1):
                sys.exit("ABBRUCH-SICHERUNG_VERAENDERT %s.description.txt (sha256 passt nicht zum INDEX)" % n)
    if st != "fehlt":
        ps = V + "/STATE-vor-bruecke.txt"
        if not os.path.isfile(ps):
            sys.exit("ABBRUCH-SICHERUNG_UNVOLLSTAENDIG STATE-vor-bruecke.txt fehlt in der Sicherung")
        if sha(open(ps, "rb").read()) != st:
            sys.exit("ABBRUCH-SICHERUNG_VERAENDERT STATE-vor-bruecke.txt (sha256 passt nicht zum INDEX)")
    return quelle, vorh


def pruefen(d):
    B, L = d["bot_id"], d["sprache"]
    Z = KIND_LABS + B + "/bruecke-" + NEU
    V = KIND_LABS + B + "/bruecke-vor-" + NEU
    ab = bool(d.get("abgeschrieben"))
    ok = bad = neu_geblieben = 0
    if d.get("alt"):
        quelle, vorh = index_lesen(V, L)
        unb = ab or quelle != "ordner"
        for s in DATEIEN[L]:
            n = s["name"]
            ps = finde_alle(d["skills_ordner"], n)
            if n not in vorh:
                neu_geblieben += bool(ps)
                print("SKILL %s war-nicht-da %s" % (n, "neu-geblieben" if ps else "nicht-vorhanden"))
                continue
            if not ps:
                bad += 1
                print("SKILL %s FEHLT" % n)
                continue
            alt_t = lies(V + "/" + n + ".SKILL.md")
            alt_c = lies(V + "/" + n + ".content.txt")
            alt_d = lies(V + "/" + n + ".description.txt") if os.path.isfile(V + "/" + n + ".description.txt") else None
            g = True
            for p in ps:
                inst = lies(p)
                if kopf_doppelt(inst):  # rueckweg
                    g = False
                    print("SKILL %s ABWEICHUNG-KOPF %s (zweiter '---'-Kopf im gespeicherten Skill)" % (n, p))
                elif rumpf(alt_c) != rumpf(inst):
                    g = False
                    print("SKILL %s ABWEICHUNG %s" % (n, p))
                elif not unb and alt_d is not None and not beschr_ok(inst, alt_d, n):
                    g = False
                    print("SKILL %s ABWEICHUNG-BESCHREIBUNG %s" % (n, p))
                elif not unb and alt_d is None and fm_bloecke(alt_t) and not (fm_bloecke(inst) and fm_bloecke(inst)[0].get("description") == fm_bloecke(alt_t)[0].get("description")):
                    g = False
                    print("SKILL %s ABWEICHUNG-BESCHREIBUNG %s" % (n, p))
            if g:
                print("SKILL %s ALT-OK" % n)
            ok += g
            bad += (not g)
        akt = stand_vergleich(V, B) if d.get("stand") else 0
        if bad or akt:
            print("BRUECKE ZURUECK ABWEICHUNG anzahl=%d von %d gesicherten%s" % (bad, len(vorh), " stand-abweichend=%d" % akt if d.get("stand") else ""))
            sys.exit(1)
        if ok != len(vorh):
            sys.exit("BRUECKE ZURUECK ABWEICHUNG zaehler")
        print("BRUECKE ZURUECK OK%s alt=%d neu-geblieben=%d%s%s" % ("-UNBELEGT" if unb else "", ok, neu_geblieben, " aktiv-und-beschreibung=wie-vor-der-bruecke" if d.get("stand") else "",
                                                               " quelle=abgeschrieben (kein Byte-Beweis)" if unb else ""))
        return
    if not os.path.isdir(Z) or not all(os.path.isfile(Z + "/" + s["name"] + e) for s in DATEIEN[L] for e in (".content.txt", ".description.txt")):
        sys.exit("ABBRUCH-NICHT_GEHOLT (erst 'holen', in der Sprache dieses Bots)")
    for s in DATEIEN[L]:
        n = s["name"]
        roh = lies(Z + "/" + n + ".content.txt")
        soll = rumpf(roh)
        beschr = lies(Z + "/" + n + ".description.txt")
        if fm_bloecke(roh) or roh.lstrip().startswith("---"):
            sys.exit("ABBRUCH-KOPF_IN_DATEI " + n + " (die Skill-Datei darf keinen '---'-Kopf tragen)")
        if sha(soll) != s["rumpf_sha"] or sha(open(Z + "/" + n + ".description.txt", "rb").read()) != s["description_sha"]:
            sys.exit("ABBRUCH-HASH_DATEI " + n)
        ps = finde_alle(d["skills_ordner"], n)
        if not ps:
            bad += 1
            print("SKILL %s FEHLT" % n)
            continue
        g = True
        for p in ps:
            inst = lies(p)
            if kopf_doppelt(inst):  # hinweg
                g = False
                print("SKILL %s ABWEICHUNG-KOPF %s (zweiter '---'-Kopf im gespeicherten Skill)" % (n, p))
            elif rumpf(inst) != soll:
                g = False
                print("SKILL %s ABWEICHUNG %s" % (n, p))
            elif not ab and not beschr_ok(inst, beschr, n):
                g = False
                print("SKILL %s ABWEICHUNG-BESCHREIBUNG %s" % (n, p))
        if g:
            print("SKILL %s OK%s kopien=%d" % (n, " (Text)" if ab else "", len(ps)))
        ok += g
        bad += (not g)
    if bad:
        print("BRUECKE PRUEFEN ABWEICHUNG ok=%d abweichend-oder-fehlt=%d" % (ok, bad))
        sys.exit(1)
    if ab:
        print("BRUECKE PRUEFEN OK-UNBELEGT %d/%d quelle=abgeschrieben (kein Byte-Beweis, Beschreibung nicht pruefbar)" % (ok, len(DATEIEN[L])))
    else:
        print("BRUECKE PRUEFEN OK %d/%d" % (ok, len(DATEIEN[L])))


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("holen", "ort", "state", "sichern", "pruefen"):
        sys.exit("ABBRUCH-AUFRUF holen|ort|state|sichern|pruefen")
    cmd = sys.argv[1]
    d = args_lesen(sys.argv[2:])
    args_pruefen(cmd, d)
    if cmd in ("state", "sichern", "pruefen"):
        zweig_gate(d, cmd)
    {"holen": holen, "ort": ort, "state": state, "sichern": sichern, "pruefen": pruefen}[cmd](d)
