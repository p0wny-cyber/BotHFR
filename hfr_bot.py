"""
Bot HFR -> Discord
Surveille la section Achats & Ventes de forum.hardware.fr et envoie sur Discord
les nouvelles annonces dont le titre contient un des mots clés de config.json.

Uniquement la bibliothèque standard de Python (3.9+) : rien à installer.

Utilisation :
    python hfr_bot.py            -> lance la surveillance en continu
    python hfr_bot.py --apercu   -> affiche ce qui correspond sur la page actuelle (n'envoie rien)
    python hfr_bot.py --test     -> envoie un message de test sur Discord
    python hfr_bot.py --simuler ["titre"]  -> simule l'arrivée d'une nouvelle annonce (vraie alerte Discord)
    python hfr_bot.py --simuler-modif ["titre"]  -> simule un vieux sujet réédité avec ce titre
    python hfr_bot.py --simuler-contenu ["ligne"]   -> simule un article ajouté dans le 1er message d'un sujet
    python hfr_bot.py --simuler-boutique ["ligne"]  -> simule un article ajouté dans un topic boutique
"""

import copy
import hashlib
import html
import json
import random
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
FICHIER_CONFIG = DOSSIER / "config.json"
FICHIER_ETAT = DOSSIER / "etat.json"

BASE = "https://forum.hardware.fr"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) hfr-alerte-bot/1.0"

# Une ligne de sujet dans la liste HFR
RE_LIGNE = re.compile(r'<tr class="sujet([^"]*)"[^>]*>(.*?)</tr>', re.S)
RE_SUJET = re.compile(
    r'<a href="(/hfr/AchatsVentes/[^"]+)" class="cCatTopic" title="Sujet n\D*(\d+)">(.*?)</a>', re.S
)
RE_AUTEUR = re.compile(r'class="sujetCase6[^"]*"[^>]*>(.*?)</td>', re.S)
RE_DERNIER = re.compile(r'class="sujetCase9[^"]*"[^>]*>(.*?)</td>', re.S)
RE_SOUS_CAT = re.compile(r"/hfr/AchatsVentes/([^/]+)/")


def log(msg):
    print(f"[{datetime.now():%d/%m %H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------- mots clés

def normaliser(texte):
    """minuscules, sans accents, espaces simples."""
    texte = unicodedata.normalize("NFKD", texte)
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texte.lower()).strip()


def compiler_mot_cle(mot):
    """
    Transforme un mot clé en regex :
      - insensible à la casse et aux accents
      - mot entier : "4070" ne trouve PAS "4070ti"
      - "*" = n'importe quelle suite de lettres/chiffres : "4070*" trouve 4070, 4070ti, 4070super
      - les espaces sont souples : "rtx 4070" trouve "RTX 4070", "RTX4070", "rtx-4070"
    """
    morceaux = []
    for partie in normaliser(mot).split(" "):
        morceaux.append("[a-z0-9]*".join(re.escape(p) for p in partie.split("*")))
    corps = r"[\s\-_/.]*".join(morceaux)
    return re.compile(r"(?<![a-z0-9])" + corps + r"(?![a-z0-9])")


def etiquettes(titre):
    """Le texte des [crochets] du titre (+ le premier mot, pour les titres sans crochets)."""
    t = normaliser(titre)
    morceaux = re.findall(r"\[([^\]]*)\]", t)
    morceaux.append(t.split(" ", 1)[0] if t else "")
    return " | ".join(morceaux)


def mots_trouves(titre, cfg):
    """Tous les mots clés présents dans le titre ([] si un mot exclu y est)."""
    t = normaliser(titre)
    if cfg["_types"]:
        tags = etiquettes(titre)
        if not any(rx.search(tags) for _, rx in cfg["_types"]):
            return []
    for mot, rx in cfg["_exclus"]:
        if rx.search(t):
            return []
    return [mot for mot, rx in cfg["_mots"] if rx.search(t)]


def trouver_mot_cle(titre, cfg):
    mots = mots_trouves(titre, cfg)
    return mots[0] if mots else None


# ---------------------------------------------------------------- HFR

def telecharger(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def lire_annonces(url):
    """Retourne la liste des sujets (hors post-it) de la page."""
    page = telecharger(url)
    annonces = []
    for classes, ligne in RE_LIGNE.findall(page):
        if "ligne_sticky" in classes:
            continue
        m = RE_SUJET.search(ligne)
        if not m:
            continue
        lien, sujet_id, titre = m.groups()
        auteur = RE_AUTEUR.search(ligne)
        dernier = RE_DERNIER.search(ligne)
        sc = RE_SOUS_CAT.search(lien)
        annonces.append({
            "id": sujet_id,
            "titre": html.unescape(re.sub(r"<[^>]+>", "", titre)).strip(),
            "lien": BASE + lien,
            # HFR glisse des espaces invisibles dans les pseudos
            "auteur": html.unescape(auteur.group(1)).replace("​", "").strip() if auteur else "?",
            "categorie": sc.group(1) if sc else "",
            # date du dernier message : change quand le sujet remonte
            "dernier": re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", dernier.group(1)))).strip()
                       if dernier else "",
        })
    return annonces


RE_PREMIER_MSG = re.compile(r'<div id="para\d+">(.*?)<div style="clear: both;">', re.S)
RE_BARRE = re.compile(r"<(strike|s|del)\b[^>]*>.*?</\1>", re.S | re.I)
RE_ID_LIEN = re.compile(r"sujet_(\d+)_")


def lire_boutique(url):
    """
    Topic "boutique" (titre fixe, articles listés dans le 1er message) :
    retourne {id, titre, lien, lignes} avec les lignes du 1er message.
    Le texte barré (articles vendus) est retiré.
    """
    url = re.sub(r"_\d+\.htm", "_1.htm", url.split("#")[0])  # toujours la page 1 du topic
    page = telecharger(url)
    m = RE_PREMIER_MSG.search(page)
    if not m:
        raise ValueError("premier message introuvable")
    texte = RE_BARRE.sub(" ", m.group(1))
    texte = re.sub(r"<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", texte, flags=re.I)
    texte = html.unescape(re.sub(r"<[^>]+>", " ", texte))
    lignes = [re.sub(r"\s+", " ", l).strip() for l in texte.split("\n")]
    t = re.search(r"<title>(.*?)</title>", page, re.S)
    titre = html.unescape(t.group(1)).strip() if t else url
    titre = re.sub(r" - [^-]+ - Achats & Ventes - FORUM HardWare\.fr$", "", titre)
    sid = RE_ID_LIEN.search(url)
    return {"id": sid.group(1) if sid else url, "titre": titre, "lien": url,
            "lignes": [l for l in lignes if re.search(r"\w", l)]}


def empreinte(ligne):
    return hashlib.md5(normaliser(ligne).encode("utf-8")).hexdigest()[:8]


def empreintes_texte(lignes):
    """Empreintes des lignes, en une seule chaîne compacte pour etat.json."""
    return " ".join(sorted({empreinte(l) for l in lignes}))


def lire_empreintes(stock):
    if isinstance(stock, str):
        stock = stock.split()
    return {e[:8] for e in stock}


def nouveautes(lignes, anciennes, cfg):
    """Lignes jamais vues qui contiennent un mot clé (et aucun mot exclu)."""
    nouvelles, deja = [], set()
    for l in lignes:
        emp = empreinte(l)
        if emp in anciennes or emp in deja:
            continue
        deja.add(emp)
        mots = mots_trouves(l, cfg)
        if mots:
            nouvelles.append((l, mots))
    return nouvelles


# ---------------------------------------------------------------- Discord

def envoyer_discord(webhook, payload):
    data = json.dumps(payload).encode("utf-8")
    for _ in range(5):
        req = urllib.request.Request(
            webhook, data=data,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(req, timeout=30):
                return True
        except urllib.error.HTTPError as e:
            if e.code == 429:  # trop de messages d'un coup : Discord dit combien attendre
                try:
                    attente = float(json.loads(e.read()).get("retry_after", 2))
                except Exception:
                    attente = 2
                time.sleep(attente + 0.5)
                continue
            log(f"Erreur Discord {e.code} : {e.read()[:200]!r}")
            return False
        except urllib.error.URLError as e:
            log(f"Discord injoignable : {e.reason}")
            time.sleep(5)
    return False


def message_annonce(a, mot, mention, ancien_titre=None):
    embed = {
        "title": a["titre"][:250],
        "url": a["lien"],
        "color": 0x2F6FD0,
        "fields": [
            {"name": "Mot clé", "value": mot, "inline": True},
            {"name": "Auteur", "value": a["auteur"] or "?", "inline": True},
            {"name": "Catégorie", "value": a["categorie"] or "?", "inline": True},
        ],
        "footer": {"text": f"HFR Achats & Ventes · sujet n°{a['id']}"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if ancien_titre is not None:  # vieux sujet réédité pour vendre autre chose
        embed["color"] = 0xE67E22
        embed["author"] = {"name": "✏️ Annonce modifiée"}
        embed["fields"].append({"name": "Ancien titre", "value": ancien_titre[:1000] or "?", "inline": False})
    return {
        "content": mention or None,
        "embeds": [embed],
        "allowed_mentions": {"parse": ["everyone", "roles", "users"]},
    }


def message_boutique(b, nouvelles, mention, entete="🏪 Nouveauté dans un topic boutique"):
    texte = "\n".join(f"• {l[:300]}" for l, _ in nouvelles)
    if len(texte) > 3900:
        texte = texte[:3900] + "\n…"
    mots = sorted({m for _, ms in nouvelles for m in ms})
    return {
        "content": mention or None,
        "embeds": [{
            "author": {"name": entete},
            "title": b["titre"][:250],
            "url": b["lien"],
            "description": texte,
            "color": 0x2ECC71,
            "fields": [{"name": "Mot clé", "value": ", ".join(mots)[:1000], "inline": True}],
            "footer": {"text": f"HFR Achats & Ventes · sujet n°{b['id']} · 1er message modifié"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }],
        "allowed_mentions": {"parse": ["everyone", "roles", "users"]},
    }


# ---------------------------------------------------------------- état

def charger_etat():
    if FICHIER_ETAT.exists():
        return json.loads(FICHIER_ETAT.read_text(encoding="utf-8"))
    return {"vus": {}, "id_max": 0, "titres": {}}


def sauver_etat(etat):
    # on garde les 5000 derniers sujets vus, ça suffit largement
    vus = etat["vus"]
    if len(vus) > 5000:
        etat["vus"] = dict(sorted(vus.items(), key=lambda kv: kv[1])[-5000:])
        etat["titres"] = {i: t for i, t in etat.get("titres", {}).items() if i in etat["vus"]}
        etat["derniers"] = {i: t for i, t in etat.get("derniers", {}).items() if i in etat["vus"]}
    etat["dernier_tour"] = int(time.time())
    FICHIER_ETAT.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding="utf-8")


def charger_config():
    if not FICHIER_CONFIG.exists():
        sys.exit("config.json introuvable à côté du script.\n"
                 "Copie config.exemple.json en config.json, puis mets-y ton webhook et tes mots clés.")
    try:
        cfg = json.loads(FICHIER_CONFIG.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"Erreur dans config.json, ligne {e.lineno} (ou juste avant) : "
                 f"il manque sûrement une virgule ou un guillemet.\n"
                 f"Rappel : chaque mot clé entre guillemets, séparé du suivant par une virgule, "
                 f"pas de virgule après le dernier.")
    cfg.setdefault("pages", [BASE + "/hfr/AchatsVentes/liste_sujet-1.htm"])
    # intervalle aléatoire entre min et max (l'ancien réglage "intervalle_secondes" reste accepté)
    base = cfg.get("intervalle_secondes", 120)
    cfg.setdefault("intervalle_min", base)
    cfg.setdefault("intervalle_max", base)
    cfg.setdefault("mots_exclus", [])
    cfg.setdefault("types", [])
    cfg.setdefault("mention", "")
    cfg.setdefault("alerter_vieux_sujets_remontes", False)
    cfg.setdefault("alerter_titres_modifies", True)
    cfg.setdefault("lire_premier_message", True)
    cfg["boutiques"] = [u.strip() for u in cfg.get("boutiques", []) if u.strip()]
    cfg["intervalle_boutiques_minutes"] = max(5, float(cfg.get("intervalle_boutiques_minutes", 10)))
    for u in cfg["boutiques"]:
        if not RE_ID_LIEN.search(u):
            sys.exit(f"Dans \"boutiques\" de config.json, ce n'est pas un lien de topic HFR : {u}\n"
                     f"Copie le lien du topic depuis ton navigateur (il contient « sujet_123456_1.htm »).")
    cfg["intervalle_min"] = max(45, int(cfg["intervalle_min"]))  # on reste poli avec HFR
    cfg["intervalle_max"] = max(cfg["intervalle_min"], int(cfg["intervalle_max"]))
    cfg["_mots"] = [(m, compiler_mot_cle(m)) for m in cfg.get("mots_cles", []) if m.strip()]
    cfg["_exclus"] = [(m, compiler_mot_cle(m)) for m in cfg["mots_exclus"] if m.strip()]
    cfg["_types"] = [(m, compiler_mot_cle(m)) for m in cfg["types"] if m.strip()]
    if not cfg["_mots"]:
        sys.exit("Aucun mot clé dans config.json (\"mots_cles\").")
    return cfg


def webhook_ok(cfg):
    w = cfg.get("webhook_discord", "")
    return w.startswith("https://discord.com/api/webhooks/") or w.startswith("https://discordapp.com/api/webhooks/")


# ---------------------------------------------------------------- démarrage

def duree_lisible(secondes):
    secondes = int(secondes)
    j, reste = divmod(secondes, 86400)
    h, reste = divmod(reste, 3600)
    m, s = divmod(reste, 60)
    morceaux = []
    if j:
        morceaux.append(f"{j} j")
    if h:
        morceaux.append(f"{h} h")
    if m and not j:
        morceaux.append(f"{m} min")
    if not morceaux:
        morceaux.append(f"{s} s")
    return " ".join(morceaux)


def message_demarrage(cfg, etat):
    """Au lancement : depuis combien de temps le bot était arrêté (coupure du VPS, plantage...)."""
    dernier = etat.get("dernier_tour")
    if dernier is None and FICHIER_ETAT.exists() and etat["vus"]:
        dernier = FICHIER_ETAT.stat().st_mtime  # anciens etat.json : date du fichier
    if dernier is None:
        texte = "🟢 **Bot HFR démarré** (premier lancement)."
    else:
        arret = max(0, time.time() - dernier)
        quand = datetime.fromtimestamp(dernier).strftime("%d/%m/%Y à %H:%M")
        icone = "🟠" if arret > 15 * 60 else "🟢"
        texte = (f"{icone} **Bot HFR redémarré** : il était arrêté depuis **{duree_lisible(arret)}** "
                 f"(dernière vérification le {quand}).")
        if arret > 15 * 60:
            texte += "\nLes annonces publiées pendant la coupure et déjà descendues en page 2 n'ont pas pu être vues."
    log(texte.replace("**", ""))
    envoyer_discord(cfg["webhook_discord"], {"content": texte})


# ---------------------------------------------------------------- boucle

def tirer_attente(cfg):
    return random.uniform(cfg["intervalle_min"], cfg["intervalle_max"])


def attendre(cfg):
    time.sleep(tirer_attente(cfg))


MAX_CONTENUS_PAR_SCAN = 3   # 1ers messages lus au plus par scan
MAX_CONTENUS = 1500         # 1ers messages gardés en mémoire


def un_tour(cfg, etat, envoyer=True, lecteur=None, lecteur_topic=None):
    """
    Un sujet est "nouveau" si son numéro n'a jamais été vu.
    Les numéros HFR augmentent à chaque création de sujet : un sujet dont le numéro est
    plus petit que le plus grand déjà vu existait avant, c'est un vieux sujet qui
    remonte parce que quelqu'un y a répondu -> ignoré (sauf si alerter_vieux_sujets_remontes).

    Le titre de chaque sujet est mémorisé. Si le vendeur réédite son sujet pour vendre
    autre chose et que le nouveau titre contient un mot clé que l'ancien n'avait pas,
    on alerte (alerter_titres_modifies).

    La date du dernier message de chaque sujet est mémorisée : quand elle change, le sujet
    vient de remonter et on relit son 1er message (lire_premier_message), pour repérer
    les articles ajoutés sans changer le titre.
    """
    stats = {"sujets": 0, "nouveaux": 0, "remontes": 0, "modifies": 0, "alertes": 0, "erreurs": 0,
             "contenus_lus": 0}
    if "id_max" not in etat:  # anciens etat.json
        etat["id_max"] = max((int(i) for i in etat["vus"]), default=0)
    titres = etat.setdefault("titres", {})  # anciens etat.json : pas de titres
    premiere = "derniers" not in etat  # anciens etat.json : on note les dates sans rien lire
    derniers = etat.setdefault("derniers", {})
    ids_boutiques = {RE_ID_LIEN.search(u).group(1) for u in cfg.get("boutiques", [])}
    candidats, alertes_titre = [], set()
    id_max_avant = etat["id_max"]
    for url in cfg["pages"]:
        try:
            annonces = (lecteur or lire_annonces)(url)
        except Exception as e:
            log(f"Impossible de lire {url} : {e}")
            stats["erreurs"] += 1
            continue
        if not annonces:
            log(f"Aucun sujet trouvé sur {url} (HFR a changé sa page ?)")
        stats["sujets"] += len(annonces)
        for a in annonces:
            deja_vu = etat["vus"].get(a["id"])
            ancien_titre = titres.get(a["id"])
            etat["vus"][a["id"]] = int(time.time())
            etat["id_max"] = max(etat["id_max"], int(a["id"]))
            titres[a["id"]] = a["titre"]
            if (cfg.get("lire_premier_message", True) and a["id"] not in ids_boutiques
                    and a.get("dernier", "") != derniers.get(a["id"])):
                if envoyer and not premiere:
                    candidats.append(a)
                else:
                    derniers[a["id"]] = a.get("dernier", "")
            if not envoyer:
                continue
            if deja_vu:
                if ancien_titre is None or normaliser(ancien_titre) == normaliser(a["titre"]):
                    continue
                stats["modifies"] += 1
                gagnes = [m for m in mots_trouves(a["titre"], cfg) if m not in mots_trouves(ancien_titre, cfg)]
                if gagnes and cfg["alerter_titres_modifies"]:
                    log(f"   ✏️🔔 ALERTE annonce modifiée [{gagnes[0]}] « {ancien_titre} »  ->  "
                        f"« {a['titre']} »  ->  {a['lien']}")
                    envoyer_discord(cfg["webhook_discord"],
                                    message_annonce(a, gagnes[0], cfg["mention"], ancien_titre))
                    stats["alertes"] += 1
                    alertes_titre.add(a["id"])
                else:
                    log(f"   · titre modifié, pas pour toi : « {ancien_titre} »  ->  « {a['titre']} »")
                continue
            if int(a["id"]) < id_max_avant and not cfg["alerter_vieux_sujets_remontes"]:
                stats["remontes"] += 1
                continue
            stats["nouveaux"] += 1
            mot = trouver_mot_cle(a["titre"], cfg)
            if mot:
                log(f"   🔔 ALERTE [{mot}] {a['titre']}  ->  {a['lien']}")
                envoyer_discord(cfg["webhook_discord"], message_annonce(a, mot, cfg["mention"]))
                stats["alertes"] += 1
                alertes_titre.add(a["id"])
            else:
                log(f"   · nouveau sujet, pas pour toi : {a['titre']}")
    lire_contenus(cfg, etat, candidats, envoyer and not premiere, alertes_titre, stats, lecteur_topic)
    return stats


def lire_contenus(cfg, etat, candidats, envoyer, alertes_titre, stats, lecteur_topic=None):
    """
    Sujets qui viennent de remonter (ou d'apparaître) : on lit leur 1er message.
    Si on l'avait déjà lu, chaque nouvelle ligne avec un mot clé déclenche une alerte
    (le vendeur a ajouté un article sans changer le titre). Sinon on le mémorise.
    Au plus MAX_CONTENUS_PAR_SCAN lectures par scan, le reste passe au scan suivant.
    """
    derniers = etat["derniers"]
    contenus = etat.setdefault("contenus", {})
    for a in candidats[:MAX_CONTENUS_PAR_SCAN]:
        derniers[a["id"]] = a.get("dernier", "")
        try:
            if lecteur_topic is None and stats["contenus_lus"]:
                time.sleep(random.uniform(1, 3))  # pas de rafale de requêtes vers HFR
            b = (lecteur_topic or lire_boutique)(a["lien"])
        except Exception as ex:
            log(f"   1er message illisible ({a['titre']}) : {ex}")
            continue
        stats["contenus_lus"] += 1
        ancien = contenus.pop(a["id"], None)
        contenus[a["id"]] = empreintes_texte(b["lignes"])  # remis en fin = le plus récent
        if ancien is None or not envoyer or a["id"] in alertes_titre:
            continue
        nouvelles = nouveautes(b["lignes"], lire_empreintes(ancien), cfg)
        if nouvelles:
            for l, mots in nouvelles:
                log(f"   📝🔔 ALERTE 1er message modifié [{mots[0]}] « {a['titre']} » : {l}")
            envoyer_discord(cfg["webhook_discord"], message_boutique(
                dict(b, titre=a["titre"], id=a["id"]), nouvelles, cfg["mention"],
                entete="📝 Article ajouté dans le 1er message"))
            stats["alertes"] += 1
    while len(contenus) > MAX_CONTENUS:
        contenus.pop(next(iter(contenus)))


def tour_boutiques(cfg, etat, envoyer=True, lecteur=None, forcer=False):
    """
    Topics "boutique" : le titre ne change jamais, le vendeur modifie son 1er message.
    Chaque topic est relu toutes les ~intervalle_boutiques_minutes (pas à chaque scan,
    pour limiter le trafic). On retient une empreinte de chaque ligne du 1er message ;
    une ligne jamais vue qui contient un mot clé (et pas de mot exclu, et pas barrée)
    déclenche une alerte. La première lecture d'un topic mémorise sans alerter.
    """
    stats = {"verifiees": 0, "alertes": 0, "erreurs": 0}
    bq = etat.setdefault("boutiques", {})
    ids = {RE_ID_LIEN.search(u).group(1): u for u in cfg["boutiques"]}
    for sid in list(bq):
        if sid not in ids:  # retiré de config.json
            del bq[sid]
    maintenant = time.time()
    for sid, url in ids.items():
        e = bq.get(sid)
        if e and not forcer and maintenant < e.get("prochain", 0):
            continue
        try:
            b = (lecteur or lire_boutique)(url)
        except Exception as ex:
            log(f"   Boutique illisible {url} : {ex}")
            stats["erreurs"] += 1
            if e:
                e["prochain"] = maintenant + 60 * cfg["intervalle_boutiques_minutes"]
            continue
        stats["verifiees"] += 1
        prochain = maintenant + 60 * cfg["intervalle_boutiques_minutes"] * random.uniform(0.8, 1.2)
        if e is None:
            bq[sid] = {"titre": b["titre"], "lignes": empreintes_texte(b["lignes"]), "prochain": prochain}
            log(f"   🏪 Boutique « {b['titre']} » mémorisée ({len(b['lignes'])} lignes), "
                f"on surveille les nouveautés.")
            continue
        nouvelles = nouveautes(b["lignes"], lire_empreintes(e["lignes"]), cfg)
        e.update(titre=b["titre"], lignes=empreintes_texte(b["lignes"]), prochain=prochain)
        if nouvelles and envoyer:
            for l, mots in nouvelles:
                log(f"   🏪🔔 ALERTE boutique [{mots[0]}] « {b['titre']} » : {l}")
            envoyer_discord(cfg["webhook_discord"], message_boutique(b, nouvelles, cfg["mention"]))
            stats["alertes"] += 1
    return stats


def simuler_boutique(cfg, args):
    """
    python3 hfr_bot.py --simuler-boutique ["ligne ajoutée"]
    Relit le 1er topic de "boutiques" et fait comme si le vendeur venait d'y ajouter
    cette ligne. Vraie alerte Discord. etat.json n'est pas modifié.
    """
    if not cfg["boutiques"]:
        sys.exit("Aucun topic dans \"boutiques\" de config.json : ajoute d'abord le lien d'un topic boutique.")
    i = args.index("--simuler-boutique")
    ligne = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") \
        else "AMD Ryzen 7 5800X3D en boîte - 180€ (SIMULATION)"
    url = cfg["boutiques"][0]
    vraie = lire_boutique(url)
    log(f"SIMULATION : ajout de la ligne « {ligne} » dans la boutique « {vraie['titre']} »")
    if not mots_trouves(ligne, cfg):
        log("Cette ligne ne contient aucun de tes mots clés (ou contient un mot exclu) : il n'y aura pas d'alerte.")
    etat = copy.deepcopy(charger_etat())
    cfg = dict(cfg, boutiques=[url])
    etat.setdefault("boutiques", {}).pop(vraie["id"], None)
    tour_boutiques(cfg, etat, envoyer=False, lecteur=lambda u: vraie)  # état actuel du topic
    modifiee = dict(vraie, lignes=vraie["lignes"] + [ligne])
    st = tour_boutiques(cfg, etat, lecteur=lambda u: modifiee, forcer=True)
    log(f"Résultat : {st['alertes']} alerte(s) envoyée(s) sur Discord. etat.json n'a pas été modifié.")


def simuler(cfg, args):
    """
    python3 hfr_bot.py --simuler ["titre de l'annonce"]
    Lit la vraie page HFR, y ajoute en haut un faux sujet tout neuf, et fait passer le tout
    par le même code que la surveillance (filtres, mots clés, envoi Discord).
    Travaille sur une mémoire à part : etat.json n'est pas modifié.
    """
    i = args.index("--simuler")
    titre = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") \
        else "[VDS] AMD Ryzen 7 5800X3D + ventirad - 180€ fdpin (SIMULATION)"
    cfg = dict(cfg, lire_premier_message=False)  # le faux sujet n'a pas de 1er message à lire
    url = cfg["pages"][0]
    vraie_page = lire_annonces(url)
    faux = {
        "id": str(max((int(a["id"]) for a in vraie_page), default=0) + 1),
        "titre": titre,
        "lien": url,  # le faux sujet n'existe pas : le lien ouvre la liste A&V
        "auteur": "simulation",
        "categorie": "Hardware",
    }
    log(f"SIMULATION : faux nouveau sujet n°{faux['id']} « {titre} »")
    if not trouver_mot_cle(titre, cfg):
        log("Ce titre ne contient aucun de tes mots clés (ou contient un mot exclu) : il n'y aura pas d'alerte.")
    etat = {"vus": {}, "id_max": 0}  # mémoire neuve : seule la fausse annonce peut alerter
    un_tour(cfg, etat, envoyer=False, lecteur=lambda u: vraie_page if u == url else [])
    st = un_tour(cfg, etat, lecteur=lambda u: [faux] + vraie_page if u == url else [])
    log(f"Résultat : {st['alertes']} alerte(s) envoyée(s) sur Discord. etat.json n'a pas été modifié.")


def simuler_modif(cfg, args):
    """
    python3 hfr_bot.py --simuler-modif ["nouveau titre"]
    Prend un vrai sujet de la page HFR et fait comme si son vendeur venait de le rééditer
    avec ce nouveau titre. Vraie alerte Discord si le nouveau titre a un mot clé que
    l'ancien n'avait pas. etat.json n'est pas modifié.
    """
    i = args.index("--simuler-modif")
    titre = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") \
        else "[VDS] AMD Ryzen 7 5800X3D + ventirad - 180€ fdpin (SIMULATION titre modifié)"
    cfg = dict(cfg, lire_premier_message=False)
    url = cfg["pages"][0]
    vraie_page = lire_annonces(url)
    if not vraie_page:
        sys.exit("Impossible de lire la page HFR.")
    cible = vraie_page[-1]
    log(f"SIMULATION : le sujet n°{cible['id']} « {cible['titre']} » est réédité en « {titre} »")
    etat = {"vus": {}, "id_max": 0}
    un_tour(cfg, etat, envoyer=False, lecteur=lambda u: vraie_page if u == url else [])  # ancien titre mémorisé
    page_modifiee = [dict(cible, titre=titre)] + vraie_page[:-1]  # le sujet remonte en haut avec son nouveau titre
    st = un_tour(cfg, etat, lecteur=lambda u: page_modifiee if u == url else [])
    log(f"Résultat : {st['alertes']} alerte(s) envoyée(s) sur Discord. etat.json n'a pas été modifié.")


def simuler_contenu(cfg, args):
    """
    python3 hfr_bot.py --simuler-contenu ["ligne ajoutée"]
    Prend un vrai sujet de la page HFR, lit son vrai 1er message, puis fait comme si le
    vendeur y avait ajouté cette ligne (sans toucher au titre) et remonté son sujet.
    Vraie alerte Discord. etat.json n'est pas modifié.
    """
    i = args.index("--simuler-contenu")
    ligne = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") \
        else "AMD Ryzen 7 5800X3D en boîte - 180€ (SIMULATION article ajouté)"
    cfg = dict(cfg, lire_premier_message=True, boutiques=[])
    url = cfg["pages"][0]
    vraie_page = lire_annonces(url)
    if not vraie_page:
        sys.exit("Impossible de lire la page HFR.")
    cible = vraie_page[-1]
    contenu = lire_boutique(cible["lien"])
    log(f"SIMULATION : ajout de la ligne « {ligne} » dans le 1er message du sujet n°{cible['id']} "
        f"« {cible['titre']} » ({len(contenu['lignes'])} lignes), qui remonte en page 1")
    if not mots_trouves(ligne, cfg):
        log("Cette ligne ne contient aucun de tes mots clés (ou contient un mot exclu) : il n'y aura pas d'alerte.")
    etat = {"vus": {}, "id_max": 0}  # mémoire neuve : seule la simulation peut alerter
    un_tour(cfg, etat, envoyer=False, lecteur=lambda u: vraie_page if u == url else [])
    etat["contenus"] = {cible["id"]: empreintes_texte(contenu["lignes"])}  # 1er message déjà lu avant
    remonte = dict(cible, dernier=cible["dernier"] + " (nouveau message)")
    modifie = dict(contenu, lignes=contenu["lignes"] + [ligne])
    st = un_tour(cfg, etat, lecteur=lambda u: [remonte] + vraie_page[:-1] if u == url else [],
                 lecteur_topic=lambda u: modifie)
    log(f"Résultat : {st['alertes']} alerte(s) envoyée(s) sur Discord. etat.json n'a pas été modifié.")


def main():
    # la console Windows n'aime pas les emojis / ═ des titres HFR
    for flux in (sys.stdout, sys.stderr):
        try:
            flux.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    cfg = charger_config()
    args = sys.argv[1:]

    if "--apercu" in args:
        for url in cfg["pages"]:
            print(f"\n== {url}")
            for a in lire_annonces(url):
                mot = trouver_mot_cle(a["titre"], cfg)
                print(f"  {'>> ' + mot.ljust(14) if mot else ' ' * 17}  {a['titre']}")
        for url in cfg["boutiques"]:
            b = lire_boutique(url)
            print(f"\n== Boutique « {b['titre']} » ({len(b['lignes'])} lignes, texte barré ignoré)")
            for l in b["lignes"]:
                mots = mots_trouves(l, cfg)
                if mots:
                    print(f"  >> {mots[0].ljust(14)}  {l[:150]}")
        return

    if not webhook_ok(cfg):
        sys.exit("Mets l'URL de ton webhook Discord dans config.json (\"webhook_discord\").")

    if "--simuler-boutique" in args:
        simuler_boutique(cfg, args)
        return

    if "--simuler-contenu" in args:
        simuler_contenu(cfg, args)
        return

    if "--simuler-modif" in args:
        simuler_modif(cfg, args)
        return

    if "--simuler" in args:
        simuler(cfg, args)
        return

    if "--test" in args:
        ok = envoyer_discord(cfg["webhook_discord"], {"content": "✅ Bot HFR connecté. Mots clés : "
                             + ", ".join(m for m, _ in cfg["_mots"])})
        print("Message envoyé." if ok else "Échec de l'envoi.")
        return

    etat = charger_etat()
    message_demarrage(cfg, etat)
    if not etat["vus"]:
        # Au tout premier lancement on mémorise ce qui est déjà en ligne sans rien envoyer,
        # sinon tu recevrais d'un coup toutes les annonces de la page.
        un_tour(cfg, etat, envoyer=False)
        sauver_etat(etat)
        log(f"Premier lancement : {len(etat['vus'])} sujets mémorisés, on surveille les nouveaux.")
        attendre(cfg)

    log(f"Surveillance de {len(cfg['pages'])} page(s) toutes les {cfg['intervalle_min']} à {cfg['intervalle_max']} s. "
        f"Mots clés : {', '.join(m for m, _ in cfg['_mots'])}"
        f" | Types : {', '.join(cfg['types']) or 'tous'}"
        f" | Boutiques : {len(cfg['boutiques'])} (relues toutes les ~{cfg['intervalle_boutiques_minutes']:g} min)")
    scan = 0
    try:
        while True:
            scan += 1
            try:
                st = un_tour(cfg, etat)
                sb = tour_boutiques(cfg, etat)
                sauver_etat(etat)
                resume = (f"Scan #{scan} : {st['sujets']} sujets lus, {st['nouveaux']} nouveau(x), "
                          f"{st['alertes'] + sb['alertes']} alerte(s)")
                if sb["verifiees"]:
                    resume += f", {sb['verifiees']} boutique(s) relue(s)"
                if sb["erreurs"]:
                    resume += f", {sb['erreurs']} boutique(s) illisible(s)"
                if st["contenus_lus"]:
                    resume += f", {st['contenus_lus']} 1er(s) message(s) relu(s)"
                if st["modifies"]:
                    resume += f", {st['modifies']} titre(s) modifié(s)"
                if st["remontes"]:
                    resume += f", {st['remontes']} vieux sujet(s) remonté(s) ignoré(s)"
                if st["erreurs"]:
                    resume += f", {st['erreurs']} page(s) illisible(s)"
            except Exception as e:  # le bot ne doit pas s'arrêter pour une erreur passagère
                resume = f"Scan #{scan} : erreur ({e})"
            pause = tirer_attente(cfg)
            log(f"{resume} - prochain scan dans {pause:.0f} s")
            time.sleep(pause)
    except KeyboardInterrupt:
        log("Arrêt.")

if __name__ == "__main__":
    main()
