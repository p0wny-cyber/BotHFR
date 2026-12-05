# Bot HFR → Discord

Ce bot surveille **Achats & Ventes** sur forum.hardware.fr. Il t'envoie sur Discord chaque **nouvelle annonce** dont le titre contient un de tes mots clés.

## 1. Créer le webhook Discord (2 min)

1. Sur ton serveur Discord, ouvre **Paramètres du salon** (roue dentée à côté du salon) → **Intégrations** → **Webhooks** → **Nouveau webhook**.
2. Donne-lui un nom (par ex. « HFR »), puis clique sur **Copier l'URL du webhook**.
3. Copie `config.exemple.json` en `config.json`, puis colle cette URL dans `config.json` à la place de `COLLE_ICI_L_URL_DE_TON_WEBHOOK`.

> Cette URL permet à n'importe qui de poster dans ton salon : ne la partage pas. `config.json` est exclu de Git (voir `.gitignore`) pour qu'elle ne parte jamais sur GitHub.

## 2. Régler `config.json`

| Clé | Rôle |
|---|---|
| `mots_cles` | Les mots à chercher dans les titres. |
| `types` | Types d'annonce acceptés, cherchés seulement dans les `[crochets]` du titre : `"VDS"`, `"ACH*"` (ACH et ACHAT), `"ECH"`, `"DON"`… Il suffit d'un seul. Liste vide `[]` = tous les types. Une annonce doit être d'un de ces types **et** contenir un mot clé. |
| `mots_exclus` | Si le titre contient un de ces mots, on ignore l'annonce (par ex. `"vendu"`, ou `"ach"` pour ne garder que les ventes). |
| `mention` | Texte ajouté au message, par ex. `"@everyone"` ou `"<@TON_ID_DISCORD>"` pour recevoir une notif sur ton téléphone. Laisse `""` si tu n'en veux pas. |
| `alerter_vieux_sujets_remontes` | `false` (conseillé) : seuls les sujets **créés** après le lancement du bot déclenchent une alerte. Un vieux sujet qui remonte en page 1 parce que quelqu'un y a répondu est ignoré. `true` : ces sujets remontés déclenchent aussi une alerte (une seule fois chacun). |
| `alerter_titres_modifies` | `true` (par défaut) : le bot retient le titre de chaque sujet. Si un vendeur réédite son vieux sujet pour vendre autre chose et que le **nouveau titre contient un mot clé que l'ancien n'avait pas**, tu reçois une alerte orange « ✏️ Annonce modifiée » avec l'ancien titre. Un simple changement de prix sur une annonce qui t'intéressait déjà n'envoie rien. `false` pour désactiver. |
| `intervalle_min` / `intervalle_max` | Temps entre deux vérifications, tiré au hasard entre ces deux valeurs à chaque fois (par ex. 55 et 79 s). Minimum 45 s. Reste raisonnable pour ne pas te faire bloquer par HFR. |
| `pages` | Les pages surveillées. Par défaut, toute la section A&V. Pour une seule sous-catégorie, mets par exemple `https://forum.hardware.fr/hfr/AchatsVentes/Hardware/liste_sujet-1.htm` (autres choix : `pc-portables`, `Telephonie`, `tablettes`, `Photo-Audio-Video`, `audio-video`, `Softs-livres`, `Divers-4`). |
| `lire_premier_message` | `true` (par défaut) : quand un sujet **remonte** en page 1 (le vendeur fait un « up » ou quelqu'un répond), le bot relit son **1er message**. Si le vendeur y a ajouté un article avec un de tes mots clés **sans changer le titre**, tu reçois une alerte « 📝 Article ajouté dans le 1er message ». Marche pour **tous** les sujets, quel que soit leur nom. Au plus 3 lectures par scan, environ 10 requêtes de plus par heure. La 1re fois que le bot lit un sujet, il retient son contenu sans alerter. `false` pour désactiver. |
| `boutiques` | En plus, pour être sûr de ne rien rater : liens de topics « boutique », dont le titre ne change jamais et où le vendeur ajoute ses articles dans le **1er message** (par ex. « La cabane à … »). Copie le lien du topic depuis ton navigateur : `["https://forum.hardware.fr/hfr/AchatsVentes/Hardware/xxx-sujet_361812_1.htm"]`. Le bot relit le 1er message et t'envoie une alerte verte « 🏪 Nouveauté » pour chaque **nouvelle ligne** qui contient un mot clé. Le texte **barré** (articles vendus) et les lignes avec un mot exclu sont ignorés. Une baisse de prix sur une ligne qui t'intéresse compte comme une nouveauté. |
| `intervalle_boutiques_minutes` | Toutes les combien de minutes relire chaque topic boutique (10 par défaut, minimum 5). Chaque boutique = 1 requête de plus vers HFR à chaque relecture. |

**Comment s'écrivent les mots clés :**
- Majuscules et accents ne comptent pas : `ecran` trouve « Écran ».
- Le mot doit être entier : `4070` ne trouve **pas** « 4070Ti ».
- `*` remplace n'importe quelle suite de lettres ou de chiffres : `4070*` trouve 4070, 4070Ti et 4070Super.
- Les espaces sont souples : `rtx 4070` trouve « RTX 4070 », « RTX4070 » et « rtx-4070 ».

## 3. Lancer

Il faut Python 3.9 ou plus récent (https://www.python.org), sans rien d'autre à installer.

```
python hfr_bot.py --apercu   # montre ce qui correspond sur la page actuelle, n'envoie rien
python hfr_bot.py --test     # envoie un message de test sur Discord
python hfr_bot.py --simuler "[VDS] Kit DDR4 2x16Go"   # simule une nouvelle annonce : vraie alerte Discord, etat.json non modifié
python hfr_bot.py --simuler-modif "[VDS] RTX 4070"    # simule un vieux sujet réédité avec ce titre
python hfr_bot.py --simuler-contenu "RTX 4070 - 450€"  # simule un article ajouté dans le 1er message d'un sujet qui remonte
python hfr_bot.py --simuler-boutique "RTX 4070 - 450€" # simule un article ajouté dans ta 1re boutique
python hfr_bot.py            # lance la surveillance (ou double-clic sur lancer.bat)
```

- Au **premier lancement**, le bot mémorise les annonces déjà en ligne sans rien envoyer. Il ne te prévient ensuite que pour les nouvelles.
- Il ne prévient qu'**une seule fois** par sujet, et seulement pour les sujets **nouvellement créés**. Chaque sujet HFR a un numéro qui augmente à chaque création : un sujet dont le numéro est plus petit que le plus récent déjà vu est un vieux sujet remonté, et il est ignoré.
- Ce qu'il a déjà vu est enregistré dans `etat.json`. Supprime ce fichier pour repartir de zéro.
- Le bot tourne **tant que la fenêtre reste ouverte** et que le PC est allumé. Pour qu'il tourne en permanence, mets-le sur une machine toujours allumée (Raspberry Pi, petit serveur ou VPS).
- Il lit les **titres** de la page 1, puis le **1er message** des seuls sujets qui viennent de remonter (et de tes `boutiques`). Il n'ouvre jamais les autres sujets. `--apercu` montre aussi les lignes de tes boutiques qui correspondent.
- Un article ajouté dans le 1er message **sans que le sujet remonte** n'est vu que si le topic est dans `boutiques`.
- Un sujet réédité n'est repéré que quand il passe sur la page surveillée (page 1), en général quand le vendeur le fait remonter (« up ») ou que quelqu'un y répond. Pour un sujet que le bot n'a jamais vu, il retient le titre la première fois, sans alerte, et alerte seulement si ce titre change ensuite.

## 4. Installer sur un serveur Linux (VPS)

Sur un VPS Debian ou Ubuntu :

```bash
git clone https://github.com/p0wny-cyber/BotHFR.git
cd BotHFR
bash install.sh
```

Le dépôt est privé : au `git clone`, GitHub demande ton pseudo, puis un **token** à la place du mot de passe. Pour le créer : GitHub → Settings → Developer settings → Personal access tokens → Fine-grained tokens. Donne-lui accès en **lecture seule** au seul dépôt BotHFR (permission « Contents : Read-only »).

Le script te demande :
- l'URL de ton webhook Discord
- tes mots clés, séparés par des virgules
- les mots à exclure (`vendu` par défaut)
- s'il doit afficher les annonces qui correspondent en ce moment, et envoyer un message de test sur Discord
- s'il doit installer le bot comme service (en arrière-plan, relancé s'il plante)
- si le bot doit se lancer **à chaque démarrage de la machine**

Il crée `config.json` (lisible par toi seul). Si tu lances le script en root, le bot tourne sous un utilisateur `hfrbot` sans droits.

Pour mettre à jour le bot plus tard :

```bash
cd BotHFR
git pull https://github.com/p0wny-cyber/BotHFR.git main
sudo systemctl restart hfr-bot
```
