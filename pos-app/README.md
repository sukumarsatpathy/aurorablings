# Aurora POS — Android and iOS app

A private app for the Aurora Blings counter, for Android and for iPhone/iPad.
It is a native shell (Capacitor 8) around the live POS at
**https://aurorablings.com/pos**, so it is not listed on the Play Store or App
Store and every web deploy updates it automatically — a rebuild is only needed
when something in this folder changes.

## What the app adds over a browser tab

| | |
|---|---|
| Full screen, own launcher icon | "Aurora POS" with the AB monogram |
| Jewelry loading screen | Diamond-ring mark + wordmark while the counter loads (`brand/ring.svg`) |
| Screen stays on | Display never sleeps while the POS is open |
| Barcode camera | Camera permission is asked the first time the scanner opens |
| Bluetooth barcode scanner | Works as before (it types like a keyboard) |
| Safe back button (Android) | On the counter, Back never leaves the sale; a quick double-press only minimises the app |
| Receipt printing (iOS) | "Print receipt" opens the iOS print sheet: AirPrint printers, or Save to Files / share as PDF |
| Invoices & WhatsApp | Invoice PDFs open in Chrome / Safari (print / share); WhatsApp and UPI links open their apps |
| Offline screen | If the server can't be reached, a reconnecting screen retries every 15 s and when the network returns |

## Install on an Android tablet or phone

1. Copy `aurora-pos-<version>.apk` to the device (WhatsApp to yourself, Drive or USB).
2. Open it. Android will ask to allow installs from that app (Files, Chrome or WhatsApp) — allow it once.
3. Open **Aurora POS**, sign in with a staff or admin account. The login stays on the device.

To update, install the newer APK over the old one. It keeps the login.

## iPhone / iPad (build on your Mac)

Apple only allows iOS apps to be built and signed on a Mac with Xcode, with an
Apple ID. Native code: `ios/App/App/AuroraPOSViewController.swift`.

One-time setup:
1. Install **Xcode** from the Mac App Store and open it once (it installs its tools).
2. Xcode → Settings → Accounts → **+** → sign in with your Apple ID.

Build and install:
```bash
cd pos-app
npm install
npm run ios          # syncs and opens ios/App/App.xcodeproj in Xcode
```
3. In Xcode, select the **App** target → **Signing & Capabilities** → tick
   *Automatically manage signing* and pick your **Team** (your name / Personal Team).
   If Xcode says the bundle ID is taken, change it to e.g. `com.aurorablings.pos.yourname`.
4. Connect the iPhone/iPad by cable, trust the Mac, and turn on
   **Settings → Privacy & Security → Developer Mode** on the device (it restarts).
5. Pick the device at the top of Xcode and press **Run** (▶). First build takes a
   few minutes (it downloads Capacitor).
6. First launch only: on the device, **Settings → General → VPN & Device Management**
   → your Apple ID → **Trust**.

How long it keeps working:
- **Free Apple ID:** the app stops opening after **7 days**. Plug in and press Run
  again to renew (the login is kept).
- **Apple Developer Program ($99/year):** builds last a year. To install without
  a cable: Product → Archive → Distribute App → **Release Testing** (Ad Hoc),
  after adding each device's UDID at developer.apple.com, then install the
  `.ipa` with Apple Configurator or Finder. TestFlight also works (builds expire
  after 90 days).

Printing on iOS: the TVS MLP-360 on the Windows laptop is a USB printer, so an
iPhone can't reach it. "Print receipt" works with any AirPrint printer, or
use Save to Files / share the PDF on WhatsApp.

## Building the Android APK

Needs JDK 21 and the Android SDK (Android Studio installs both).

```bash
cd pos-app
npm install
npm run apk          # signed release -> android/app/build/outputs/apk/release/app-release.apk
npm run apk:debug    # quick test build
```

Test against your Mac's dev server instead of production:

```bash
POS_URL=http://192.168.1.20:5173/pos npm run apk:debug
```

## Signing key — keep it safe

Release builds are signed with `android/aurora-pos-release.jks`, configured by
`android/keystore.properties`. **Both are git-ignored on purpose** (the repo is
public). Keep copies somewhere safe (password manager / Drive). If the key is
lost, the next APK cannot be installed over the existing app — you would have
to uninstall it first.

Before each new release, bump `versionCode` (+1) and `versionName` in
`android/app/build.gradle`.

## Changing the loading screen

`brand/ring.svg` (with `brand/wordmark.png` and `brand/monogram.png`) is the
source for the Android splash images, the Android 12+ launch icon
(`res/drawable-nodpi/splash_icon.png`), the iOS app icon and launch image, and
the offline page. After editing
it, regenerate the PNGs with `python3 brand/render.py` (needs `pip install cairosvg pillow`).
