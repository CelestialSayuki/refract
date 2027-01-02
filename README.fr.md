<div align="center">

<img src="docs/assets/logo.png" width="160" alt="Refract">

# Refract

**Des systèmes plus récents sur des appareils qu’Apple ne met plus à jour**

Refract s’appelait auparavant `n56-patcher`.

> *A million stories come to an end, and a million stories go on, retold.*
>
> — Arcaea

Le jour où les mises à jour se sont arrêtées, l’histoire de ces appareils n’était pas finie. Un système plus récent traverse un matériel ancien comme la lumière traverse le verre : sa trajectoire dévie, mais c’est toujours la même lumière.

D’où le nom Refract.

[简体中文](README.md) · [English](README.en.md) · [繁體中文](README.zh-TW.md) · [日本語](README.ja.md) · Français

![Host](https://img.shields.io/badge/Host-macOS%20%2F%20Linux-30363D?style=flat-square)
![Language](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)

[Site web](https://celestialsayuki.com/refract/) · [Appareils pris en charge](#appareils-pris-en-charge) · [Prise en main](#prise-en-main) · [Contribuer](#contribuer) · [Auteur](#auteur) · [Soutenir le projet](#soutenir-le-projet)

</div>

---

Refract adapte à des appareils anciens des systèmes prévus pour des modèles plus récents : des versions plus récentes d’iOS sur iPhone, et macOS sur un iPad. À partir des fichiers système d’appareils dont la puce est de la même génération, il reconstruit le noyau, le DeviceTree, le TrustCache et les fichiers de démarrage, ajoute les pilotes et composants manquants, installe le système sur ses propres volumes à côté de celui d’origine, puis le démarre depuis le mode DFU. Le système d’origine reste utilisable, et plusieurs systèmes peuvent cohabiter.

Chaque cible associe un appareil et un système, par exemple `n56-ios16` ou `j81-macos12`. Les appareils, les systèmes et les réglages de portage sont décrits séparément : ajouter un appareil ne demande que sa propre configuration et ses correctifs. Voir [l’organisation du code et l’ajout d’un appareil](docs/patch-layout.md) (en chinois).

> [!WARNING]
> Cet outil crée des volumes et écrit des fichiers système sur votre appareil : faites d’abord une sauvegarde. Ce projet n’est pas lié à Apple. Il est fourni tel quel, et vous l’utilisez à vos risques.

## Appareils pris en charge

| Appareil | Puce | Système d’origine | Systèmes adaptés | Documentation |
| --- | --- | --- | --- | --- |
| iPhone 6 Plus (`n56`) | A8 | iOS 12.5.8 | iOS 13.7, 14.8, 15.8.8, 16.7.16 | [docs/n56](docs/n56/README.md) (en chinois) |
| iPhone 6 (`n61`) | A8 | iOS 12.5.8 | iOS 13.7, 14.8, 15.8.8, 16.7.16 | [docs/n61](docs/n61/README.md) (en chinois) |
| iPhone 6s Plus (`n66`, A9 Samsung uniquement) | A9 | iOS 15.8.8 | iOS 16.7.16 (expérimental ; le système d’origine ne démarre plus ensuite) | [docs/n66](docs/n66/README.md) (en chinois) |
| iPad Air 2 (`j81`) | A8X | iPadOS 15.8.8 | macOS 12.6 ; iPadOS 16.7.16, 17.7.12 (expérimental) | [docs/j81](docs/j81/macos12.md) (en chinois) |
| iPad Air 2 Wi-Fi + Cellular (`j82`) | A8X | iPadOS 15.8.8 | macOS 12.6 (expérimental) | [docs/j82](docs/j82/README.md) (en chinois) |
| iPad mini 4 Wi-Fi (`j96`), Cellular (`j97`) | A8 | iPadOS 15.8.8 | macOS 12.6 (expérimental ; `j96` testé sur appareil, `j97` jamais) | [docs/j96](docs/j96/README.md) (en chinois) |
| iPad Air Cellular (`j72`) | A7 | iOS 12.5.8 | iPadOS 13.7, 14.8, 15.8.8, 16.7.16, 17.7.12 | [docs/j72](docs/j72/README.md) (en chinois) |
| iPad Air Wi-Fi (`j71`) | A7 | iOS 12.5.8 | iPadOS 13.7, 14.8, 15.8.8, 16.7.16 ; 17.7.12 (expérimental) | [docs/j71](docs/j71/README.md) (en chinois) |
| iPad mini 2 Wi-Fi (`j85`) | A7 | iOS 12.5.8 | iPadOS 13.7, 14.8, 15.8.8, 16.7.16 ; macOS 12.6 (expérimental) | [docs/j85](docs/j85/README.md) (en chinois) |
| iPad mini 2 Wi-Fi + Cellular (`j86`) | A7 | iOS 12.5.8 | macOS 12.6 (expérimental, bureau et accès à Internet en Wi-Fi vérifiés sur un appareil) | [docs/j86](docs/j86/README.md) (en chinois) |

Seules les versions 13.7, 14.8, 15.8.8 et 16.7.16 d’iPadOS sur J71, J72 et J85, ainsi que 17.7.12 sur J72, ne sont pas marquées expérimentales. Toutes les autres cibles sont expérimentales : chaque étape, sauf `list`, demande `--allow-experimental`. La documentation de chaque appareil indique ce qui marche et ce qui ne marche pas.

Elle donne aussi la liste des IPSW nécessaires à chaque système et les notes techniques.

## Prise en main

### 1. Préparer l’environnement

L’installation complète a besoin du SDK iPhoneOS : sur macOS, il est fourni avec Xcode (pour construire hors ligne sur l’ordinateur, les outils en ligne de commande suffisent) ; sur Linux, `tools/setup.py` le télécharge. Python 3.10 ou plus est requis. Utilisez un environnement séparé plutôt que de modifier le Python fourni avec macOS :

```sh
git clone --recursive https://github.com/CelestialSayuki/refract.git
cd refract
tools/bootstrap.sh
source .venv/bin/activate
```

Si vous avez déjà les sources et voulez seulement corriger l’architecture des outils (Intel ou ARM), lancez `tools/bootstrap.sh --host-only`. `python tools/host/doctor.py --target n56-ios15` vérifie l’environnement de l’ordinateur. Avec sudo, appelez explicitement `.venv/bin/python` pour ne pas retomber sur le Python du système.

Sur Linux (Ubuntu / Debian), installez d’abord les paquets système :

```sh
sudo apt install p7zip-full libusb-1.0-0-dev libssl-dev xxd usbmuxd libimobiledevice-utils usbutils libattr1-dev libbz2-dev zlib1g-dev clang lld llvm cmake libarchive-tools zstd
```

Sur Linux, `tools/setup.py` télécharge le SDK iPhoneOS 16.5 depuis GitHub Releases. Il ne lit pas le réglage `url.*.insteadOf` de git ; si le réseau est lent, définissez `https_proxy`, ou téléchargez vous-même [iPhoneOS16.5.sdk.tar.xz](https://github.com/theos/sdks/releases/download/master-146e41f/iPhoneOS16.5.sdk.tar.xz), vérifiez son SHA-256 (voir [tools/host/fetch_ios_sdk.py](tools/host/fetch_ios_sdk.py)) et extrayez-le dans `tools/bin/`. Il n’est pas retéléchargé si `tools/bin/iPhoneOS16.5.sdk/` existe déjà.

`tools/setup.py` crée `donors/` (outils de checkra1n, outils apfs, etc.) et compile gaster depuis ses sources. Les fichiers qui manquent encore, y compris ceux tirés des IPSW, sont ensuite complétés par `refract.py init` (`all` le lance d’abord tout seul). La première construction a besoin de l’appareil en DFU pour déchiffrer iBSS et iBEC.

Si le téléchargement de checkra1n échoue avec `CERTIFICATE_VERIFY_FAILED`, c’est que votre Python de python.org n’a pas de certificats racine. Le script se rabat automatiquement sur les certificats du système ou sur `curl`. Vous pouvez aussi lancer `Install Certificates.command` dans le dossier de Python, ou télécharger vous-même le DMG 0.12.4 et lancer hors ligne `CHECKRA1N_DMG=/chemin/checkra1n.dmg python3 tools/setup.py`.

### 2. Télécharger les IPSW

Téléchargez chez Apple les IPSW indiqués dans la documentation de votre appareil, gardez leur nom et placez-les dans `ipsw/`. La première fois qu’un système en a besoin, son DMG est extrait dans `ipsw/cache/`, puis réutilisé.

### 3. Installer et démarrer

Mettez l’appareil en DFU, lisez ses partitions, puis créez et installez un système :

```sh
.venv/bin/python refract.py slots identify
.venv/bin/python refract.py all --system new:16
# Démarrages suivants :
.venv/bin/python refract.py boot --system 16
# Mode sans échec du jailbreak (ce démarrage ignore rc.d et les LaunchDaemons du jailbreak) :
.venv/bin/python refract.py boot --system 16 --safe-mode
# Interface web locale :
.venv/bin/python gui.py
```

Sur macOS, `sudo` n’est jamais nécessaire ; sur Linux, ajoutez `sudo` devant les étapes qui écrivent le système.

S’il n’y a qu’un seul appareil dans `devices/`, il est choisi automatiquement ; sinon, précisez `--device <appareil>`.

```mermaid
flowchart LR
  A["Déchiffrer iBSS et iBEC s’ils manquent"] --> B["Passer dans le ramdisk"] --> C["Relire l’IM4M"] --> D["Installer"] --> E["Construire"] --> F["Démarrer"]
```

> [!IMPORTANT]
> - La première fois qu’il envoie les fichiers de démarrage, Refract écrit depuis iBEC un repère aléatoire, `refract-id`, dans la NVRAM. Une restauration de l’appareil l’efface ; à l’envoi suivant, Refract voit qu’il a disparu, déplace les anciennes données de l’appareil dans `state/<appareil>/stale/` et repart de zéro : il faut alors refaire `extract-im4m`, l’instantané et l’installation. Les fichiers de démarrage sont signés à nouveau automatiquement quand l’IM4M change.
> - Les systèmes multiples, les partitions, le démarrage et les instantanés du système d’origine sont expliqués dans [docs/volumes.md](docs/volumes.md) (en chinois).
> - L’interface web existe en chinois simplifié, anglais, chinois traditionnel, japonais et français ; la langue se change dans la barre du haut. Les messages de la console viennent de la ligne de commande et restent en chinois.

### Dossiers locaux

Git ignore ces dossiers :

| Dossier | Contenu |
| --- | --- |
| `ipsw/` | Les IPSW que vous téléchargez ; les fichiers qui en sont tirés vont dans `ipsw/cache/derived/` |
| `donors/` | Les fichiers créés par `tools/setup.py` |
| `state/<appareil>/<ECID>/<repère>/` | L’état de cet appareil depuis sa dernière restauration : IM4M, liste des systèmes et partitions, instantanés d’origine, sauvegardes du LLB |
| `build/` | Le résultat des constructions |

## Contribuer

Nouveaux appareils, nouveaux systèmes et corrections sont les bienvenus. Lisez d’abord [CONTRIBUTING.md](CONTRIBUTING.md). L’organisation du code est décrite dans [docs/patch-layout.md](docs/patch-layout.md), et les outils d’autres projets dans [tools/UPSTREAM.md](tools/UPSTREAM.md).

## Auteur

**CelestialSayuki (Celestial紗雪)** · [GitHub](https://github.com/CelestialSayuki) · [X](https://x.com/CelestialSayuki) · [Telegram](https://t.me/CelestialSayuki) · [Bilibili](https://space.bilibili.com/514518697) · [Email](mailto:CelestialSayuki@qq.com) · [infodrop.cn](https://infodrop.cn)

## Soutenir le projet

Si ce projet vous a aidé, [un don fait toujours plaisir](DONATE.md) 🥺

En toute honnêteté : faire tourner ces systèmes plus récents, petit à petit, a déjà consommé **plus de 3 000 dollars de jetons d’IA**… Si cela vous a fait gagner du temps, même le prix d’un café compterait beaucoup 🥺🙏

## Évolution des étoiles

<a href="https://star-history.com/#CelestialSayuki/refract&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=CelestialSayuki/refract&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=CelestialSayuki/refract&type=Date" alt="Star History">
  </picture>
</a>

## Licence

Ce projet est sous licence [GPL-3.0](LICENSE). `tools/checkra1n-kpf/` garde la licence MIT de PongoOS, comme indiqué en tête de ses fichiers, et les sous-modules suivent leur propre licence. Le dépôt ne contient aucun micrologiciel d’Apple, et les IPSW ne sont pas couverts par cette licence.
