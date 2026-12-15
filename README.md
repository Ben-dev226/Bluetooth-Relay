# KB Relay

Utilise ton téléphone comme pont pour un clavier Bluetooth : le clavier se connecte
au **téléphone**, et le téléphone envoie les touches au **PC Windows par Wi-Fi**.
Fonctionne **écran du téléphone éteint** (voir « Limites » plus bas).

```
Clavier Bluetooth ──► Téléphone Android ──Wi-Fi──► PC Windows
                      (app KB Relay)               (kb-receiver.exe)
```

## 1. Compiler avec GitHub

1. Crée un dépôt GitHub (privé ou public) et envoie-y **tout le contenu de ce dossier**
   en gardant l'arborescence (le dossier `.github` compris).
   Sur le site : *Add file → Upload files*, puis glisse tous les fichiers et dossiers.
2. Ouvre l'onglet **Actions**. Le workflow **Build** démarre tout seul
   (sinon : *Build → Run workflow*). Compte 3 à 6 minutes.
3. Quand c'est vert, ouvre l'exécution et télécharge les deux fichiers en bas, dans **Artifacts** :
   - `kb-relay-android` → contient `app-debug.apk`
   - `kb-relay-windows` → contient `kb-receiver.exe`

   (Les fichiers téléchargés sont des .zip : décompresse-les.)

## 2. Installer

**PC**
1. Lance `kb-receiver.exe`. Windows SmartScreen peut protester (programme non signé) :
   *Informations complémentaires → Exécuter quand même*.
2. Pare-feu Windows : autorise l'accès sur **réseau privé**.
3. La fenêtre affiche l'**adresse IP du PC**, le **port** et un **code d'accès**
   (gardé dans `pin.txt`, à côté du programme).

**Téléphone**
1. Installe `app-debug.apk` (autorise les sources inconnues si demandé).
2. Ouvre **KB Relay** : saisis l'IP, le port et le code, puis **Enregistrer**.
3. **Activer le service** : Réglages → Accessibilité → KB Relay.
   - Android 13 et plus : si l'option est grisée, bouton « Si c'est grisé » → menu ⋮ (3 points)
     → **Autoriser les paramètres restreints**, puis reviens l'activer.
4. **Batterie** : désactive l'économie de batterie pour KB Relay (bouton dans l'app).
   Sur Tecno / Infinix / Xiaomi / Huawei, autorise aussi le **démarrage automatique**
   et verrouille l'app dans la liste des applications récentes.
5. Appaire ton clavier Bluetooth au téléphone.

Le PC et le téléphone doivent être sur le **même réseau Wi-Fi** (ou le PC connecté
au point d'accès du téléphone).

L'app affiche **« Connecté au PC »** : tes touches vont au PC. Teste d'abord écran allumé,
puis écran éteint.

## Limites à connaître

- **Écran éteint : non garanti, à tester sur ton téléphone.** L'app passe par le service
  d'accessibilité et garde le Wi-Fi et le CPU actifs, mais le comportement dépend du modèle et
  de la version d'Android. Certains constructeurs coupent aussi les applications en arrière-plan :
  si ça s'arrête écran éteint, vérifie les réglages de batterie ci-dessus.
- **Pas de chiffrement.** Les touches (donc aussi les mots de passe que tu tapes) circulent
  en clair sur ton réseau Wi-Fi ; seul le code d'accès empêche un inconnu de se connecter au PC.
  À utiliser sur un réseau de confiance (maison, point d'accès personnel), pas sur un Wi-Fi public.
- Les fenêtres lancées **en administrateur** ignorent les touches : lance `kb-receiver.exe`
  *en tant qu'administrateur* si tu en as besoin.
- Tant que le PC est connecté, le clavier **ne tape plus sur le téléphone**. Désactive le
  relais (interrupteur dans l'app) ou ferme le programme du PC pour le récupérer.
- Les touches multimédia du clavier ne sont pas relayées. Les boutons du téléphone
  (volume, accueil, retour…) ne sont jamais interceptés.

## Disposition du clavier

Les touches sont envoyées par **position physique** : c'est Windows qui applique sa disposition
(AZERTY, QWERTY…). Règle simplement la langue du clavier dans Windows comme pour un
clavier branché normalement. Le réglage de disposition du clavier dans Android n'a pas d'effet.

## Si le clavier ne tape pas dans une machine virtuelle (VMware...)

Le programme envoie par défaut la touche virtuelle **et** le scancode, comme un vrai clavier
(`--mode both`). Si ça pose problème ailleurs, lance-le avec l'ancien mode :
`kb-receiver.exe --mode scan` (dans l'invite de commandes, dans son dossier).

## Envoyer le clavier directement dans une VM Linux (Kali...)

`receiver/receiver.py` fonctionne aussi sous Linux (il crée un clavier virtuel avec uinput).

1. Mets la carte réseau de la VM en **Bridged** (pontée) pour qu'elle ait sa propre IP sur ton Wi-Fi.
2. Dans la VM : `sudo python3 receiver.py` (Python 3 suffit, rien à installer).
   Il affiche l'IP de la VM, le port et un code.
3. Dans l'app Android : mets l'IP de la VM et son code, puis Enregistrer.
   Pour revenir au PC Windows, remets l'IP et le code du PC.

La disposition du clavier (AZERTY...) est celle de Linux : `setxkbmap fr`.

## Démarrage automatique sur le PC (facultatif)

Touches `Windows + R`, tape `shell:startup`, puis place-y un raccourci vers `kb-receiver.exe`.

## Pour les curieux

- `receiver/receiver.py` : serveur TCP + injection `SendInput`. Test sans Windows :
  `python receiver/receiver.py --dry-run`. Tests : `python -m unittest discover -s receiver -v`.
- `android/` : app Android (Java, sans dépendance externe).
