#!/usr/bin/env bash
# Installation du Bot HFR -> Discord sur un serveur Linux (Debian / Ubuntu).
# Utilisation, dans le dossier du bot :   bash install.sh
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
DOSSIER="$(pwd)"
TTY="${HFR_TTY:-/dev/tty}"   # les questions sont lues au clavier, même si le script est lancé via un pipe

vert()  { printf '\033[32m%s\033[0m\n' "$*"; }
jaune() { printf '\033[33m%s\033[0m\n' "$*"; }
rouge() { printf '\033[31m%s\033[0m\n' "$*"; }

oui() {  # oui "question" -> vrai si la réponse est o/O/oui (défaut : oui)
    local r
    read -r -p "$1 [O/n] " r <"$TTY" || true
    [[ -z "$r" || "$r" =~ ^[oOyY] ]]
}

echo
vert "=== Installation du Bot HFR -> Discord ==="
echo "Dossier : $DOSSIER"
echo

# ------------------------------------------------------------------ Python
if ! command -v python3 >/dev/null 2>&1; then
    rouge "Python 3 n'est pas installé."
    echo "Installe-le avec :  sudo apt update && sudo apt install -y python3"
    exit 1
fi
echo "Python : $(python3 --version)"

if [[ ! -f config.exemple.json ]]; then
    rouge "config.exemple.json introuvable : lance ce script depuis le dossier du bot."
    exit 1
fi

# ------------------------------------------------------------------ config.json
ECRIRE_CONFIG=1
if [[ -f config.json ]]; then
    jaune "Un config.json existe déjà."
    if ! oui "Le remplacer par une nouvelle configuration ?"; then
        ECRIRE_CONFIG=0
    fi
fi

if [[ $ECRIRE_CONFIG == 1 ]]; then
    echo
    echo "1) URL du webhook Discord"
    echo "   (Discord > Paramètres du salon > Intégrations > Webhooks > Copier l'URL du webhook)"
    while true; do
        read -r -p "   Webhook : " WEBHOOK <"$TTY"
        WEBHOOK="$(echo "$WEBHOOK" | tr -d '[:space:]')"
        if [[ "$WEBHOOK" =~ ^https://(discord|discordapp)\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]+$ ]]; then
            break
        fi
        rouge "   Ça ne ressemble pas à une URL de webhook Discord, réessaie."
    done

    echo
    echo "2) Mots clés, séparés par des virgules"
    echo "   ex : ddr4, 5800x3d, rtx 4070*, steam deck"
    echo "   (majuscules/accents ignorés ; * = n'importe quelle suite : 4070* trouve 4070ti)"
    while true; do
        read -r -p "   Mots clés : " MOTS <"$TTY"
        if [[ -n "$(echo "$MOTS" | tr -d '[:space:],')" ]]; then
            break
        fi
        rouge "   Il faut au moins un mot clé."
    done

    echo
    echo "3) Mots à exclure (optionnel), séparés par des virgules"
    read -r -p "   Exclure [vendu] : " EXCLUS <"$TTY" || true
    EXCLUS="${EXCLUS:-vendu}"

    # Construit config.json à partir de l'exemple (Python s'occupe des guillemets / accents)
    WEBHOOK="$WEBHOOK" MOTS="$MOTS" EXCLUS="$EXCLUS" python3 - <<'PY'
import json, os
cfg = json.load(open("config.exemple.json", encoding="utf-8"))
liste = lambda s: [m.strip() for m in s.split(",") if m.strip()]
cfg["webhook_discord"] = os.environ["WEBHOOK"]
cfg["mots_cles"] = liste(os.environ["MOTS"])
cfg["mots_exclus"] = liste(os.environ["EXCLUS"])
with open("config.json", "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
    f.write("\n")
print("   Mots clés  :", ", ".join(cfg["mots_cles"]))
print("   Exclus     :", ", ".join(cfg["mots_exclus"]) or "aucun")
PY
    chmod 600 config.json
    vert "config.json créé (lisible par toi seul)."
fi

# ------------------------------------------------------------------ tests
echo
if oui "Afficher ce qui correspond sur la page HFR actuelle (n'envoie rien) ?"; then
    python3 hfr_bot.py --apercu | grep '>>' || echo "   (aucune annonce actuelle ne correspond, c'est possible)"
fi
echo
if oui "Envoyer un message de test sur Discord ?"; then
    python3 hfr_bot.py --test
fi

# ------------------------------------------------------------------ service systemd
echo
if ! command -v systemctl >/dev/null 2>&1; then
    jaune "systemd n'est pas disponible : lance le bot à la main avec  python3 hfr_bot.py"
    exit 0
fi
if ! oui "Installer le bot comme service (tourne en arrière-plan, se relance s'il plante) ?"; then
    echo "OK. Lance-le à la main avec :  python3 hfr_bot.py"
    exit 0
fi

SUDO=""
if [[ $EUID -ne 0 ]]; then
    SUDO="sudo"
    echo "(le mot de passe sudo peut être demandé)"
fi

# Le bot ne tourne pas en root : utilisateur dédié sans droits.
# Le code reste à root (git pull marche toujours) ; hfrbot ne possède que config.json et etat.json.
UTILISATEUR="$(stat -c %U "$DOSSIER")"
if [[ "$UTILISATEUR" == "root" ]]; then
    UTILISATEUR="hfrbot"
    if ! id hfrbot >/dev/null 2>&1; then
        $SUDO useradd -r -s /usr/sbin/nologin hfrbot
    fi
    $SUDO touch etat.json
    $SUDO chown hfrbot: config.json etat.json
fi
$SUDO chmod 600 config.json

PYTHON="$(command -v python3)"
$SUDO tee /etc/systemd/system/hfr-bot.service >/dev/null <<EOF
[Unit]
Description=Bot HFR -> Discord
After=network-online.target
Wants=network-online.target

[Service]
User=$UTILISATEUR
WorkingDirectory=$DOSSIER
ExecStart=$PYTHON $DOSSIER/hfr_bot.py
Restart=always
RestartSec=30
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

$SUDO systemctl daemon-reload
echo
if oui "Lancer le bot automatiquement à chaque démarrage / redémarrage de la machine ?"; then
    $SUDO systemctl enable hfr-bot >/dev/null 2>&1
    AU_DEMARRAGE="oui"
else
    $SUDO systemctl disable hfr-bot >/dev/null 2>&1 || true
    AU_DEMARRAGE="non (à relancer avec : sudo systemctl start hfr-bot)"
fi
$SUDO systemctl restart hfr-bot
sleep 2

echo
if $SUDO systemctl is-active --quiet hfr-bot; then
    vert "Le bot tourne (utilisateur : $UTILISATEUR)."
    echo "Lancement au démarrage de la machine : $AU_DEMARRAGE"
else
    rouge "Le service n'a pas démarré. Regarde :  sudo journalctl -u hfr-bot -n 30"
    exit 1
fi

cat <<'EOF'

Commandes utiles :
  sudo journalctl -u hfr-bot -f     voir les scans en direct (Ctrl+C pour quitter)
  sudo systemctl status hfr-bot     est-ce qu'il tourne ?
  sudo systemctl restart hfr-bot    après avoir modifié config.json
  sudo systemctl stop hfr-bot       l'arrêter
  sudo systemctl enable hfr-bot     le lancer à chaque démarrage de la machine
  sudo systemctl disable hfr-bot    ne plus le lancer au démarrage

Mettre à jour le bot :  git pull https://github.com/p0wny-cyber/BotHFR.git main
                        puis  sudo systemctl restart hfr-bot
EOF
