# An iOS app on an iPhone, from Windows

How to build a SwiftUI app on a Windows computer and put it on an iPhone plugged into it, with
[xtool](https://github.com/xtool-org/xtool) inside WSL: no Mac, no Xcode. This is the route that works and
what broke on the way there. Proved with xtool 1.24.0, Swift 6.4.1, Ubuntu 24.04 in WSL, an Xcode 27.1
`.xip` and a free Apple ID, on iOS 27.

The app must be a Swift package xtool can build: a `Package.swift` with the app as a library product, and an
`xtool.yml` beside it (bundle id, product, `infoPath`). See xtool's own guide for a new app.

## Every time: plug in and build

1. Plug the iPhone in with a data cable and **unlock it**. Nothing else on Windows: no `usbipd attach`
   ([why](#why-not-usbipd)).
2. `check.ps1` (read-only, about 30 seconds). Every line should say `OK`; a `FIX` line gives its command.
3. In Ubuntu: `bash <repo under /mnt/c>/.claude/skills/<prefix>-ios-windows/build.sh --sync`.
4. Keep the phone unlocked until it says `INSTALLED`, then open the app.

A free Apple ID's build stops opening after **7 days**: build again.

To reach a development server on the computer: start it listening on the network (`0.0.0.0`), use the
computer's Wi-Fi address from `ipconfig`, have both on the same Wi-Fi, and allow Local Network when iOS asks.

## How the phone is reached

```
iPhone --USB--> Windows: Apple Devices' service (127.0.0.1:27015)
                   ^  netsh portproxy  <WSL address>:27015 -> 127.0.0.1:27015
                   |  firewall rule "WSL to Apple usbmuxd" (TCP 27015, WSL's addresses only)
Ubuntu (WSL): xtool / ideviceinfo with USBMUXD_SOCKET_ADDRESS=<WSL address>:27015
```

Windows keeps the phone; Ubuntu talks to Apple's own device service over the network (the workaround in
[xtool #19](https://github.com/xtool-org/xtool/issues/19#issuecomment-2898986718)). The scripts set
`USBMUXD_SOCKET_ADDRESS` themselves; by hand, put this in `~/.bashrc`:

```bash
export USBMUXD_SOCKET_ADDRESS="$(ip route list default | awk '{print $3}'):27015"
```

**The WSL address can change** after Windows restarts. `check.ps1` notices and prints the `netsh` lines that
move the forward.

## First time on a laptop

In this order. *admin* means PowerShell as administrator, run by the person.

1. **WSL with Ubuntu** (*admin*): `wsl --install -d Ubuntu-24.04`, restart. `wsl -l -v` gives the name for
   `WSL_DISTRO` in `ios.config.sh`.
2. **Swift** in Ubuntu, with swiftly: [swift.org/install/linux](https://swift.org/install/linux).
3. **xtool**: [Updating xtool](#updating-xtool). AppImages need `sudo apt-get install libfuse2t64`.
4. **iPhone tools** in Ubuntu: `sudo apt-get install usbmuxd libimobiledevice-utils rsync`.
5. **Apple Devices** from the Microsoft Store (or iTunes). Open it once with the phone plugged in and tap
   **Trust** on the phone.
6. **The forward and the firewall** (*admin*): `check.ps1` prints both with the right address. The firewall rule
   is tied to WSL's address range, not to its adapter: Windows makes a new adapter at each WSL restart, and a
   rule tied to the old one silently stops matching.
7. **The iOS SDK and the Apple login** in Ubuntu: download an Xcode `.xip` from
   [developer.apple.com/download/all](https://developer.apple.com/download/all/?q=Xcode) in a browser, then
   `xtool setup` and give it `/mnt/c/Users/<you>/Downloads/Xcode_<version>.xip`.
8. **A clone inside Ubuntu** (WSL reads `/mnt/c` slowly), at the `WSL_CLONE` of `ios.config.sh`.
9. **Developer Mode** on the phone: with it plugged in, `idevicedevmodectl reveal` in Ubuntu (the switch is
   hidden until a developer tool asks), then Settings → Privacy & Security → Developer Mode, and let it restart.
10. Build. After the first install, on the phone: Settings → General → **VPN & Device Management** → your
    Apple ID → **Trust**.

## Updating xtool

```bash
curl -fL "https://github.com/xtool-org/xtool/releases/latest/download/xtool-$(uname -m).AppImage" -o xtool
chmod +x xtool && sudo mv xtool /usr/local/bin/ && xtool --version
```

After an update the first build may say *Darwin SDK is out of date* and rebuild it from the `.xip` (several
minutes, once), and xtool may want `xtool auth login` again.

## The Apple login

`xtool auth login` asks for the Apple ID's password and the code Apple sends. The person types it; it never goes
on a command line (shell history, logs).

- **Password mode** uses Apple's private sign-in, so xtool suggests a spare Apple ID. `xtool auth logout` deletes
  the saved session.
- **API key mode** (`xtool auth login --mode key`) needs the paid Apple Developer Program: an App Store Connect
  Team Key with the App Manager role. No password, revocable, and builds last a year.
- **TestFlight** needs the paid program, and the upload still goes through a Mac.

With a free Apple ID, xtool registers the app as `XTL-<team id>.<bundle id>` (`xtool ds identifiers` shows it).

## The current design

xtool's linker records the deployment target as the SDK in the binary, and iOS draws the app from that: an app
for iOS 17 and up comes out in the iOS 17 look (a flat tab bar, no Liquid Glass). To fix it, name a variable in
`LINK_SDK_VAR` and have `Package.swift` pass it on; the last `-platform_version` wins, and Xcode never sets the
variable:

```swift
let linkSDK = ProcessInfo.processInfo.environment["MYAPP_LINK_SDK"].flatMap { $0.isEmpty ? nil : $0 }
let sdkVersionFlags: [LinkerSetting] = linkSDK.map {
    [.unsafeFlags(["-Xlinker", "-platform_version", "-Xlinker", "ios", "-Xlinker", "17.0", "-Xlinker", $0])]
} ?? []   // linkerSettings: sdkVersionFlags on the app's target
```

## Tests on Linux

SwiftUI exists only on Apple's platforms. Keep the logic in a target of its own, and leave the screens out of
`Package.swift` when a variable of your choosing is set; name it in `TEST_ENV` ("MYAPP_CORE_ONLY=1"):

```swift
let coreOnly = ProcessInfo.processInfo.environment["MYAPP_CORE_ONLY"] == "1"
```

## What goes wrong, and the fix

| Symptom | Cause | Fix |
|---|---|---|
| `xtool dev` stops at `[Connecting] 100%`; `ideviceinfo` then says `Mux error (-8)` | The phone went through usbipd, which drops it as soon as the app is sent | Use the route above. *admin* `usbipd unbind --busid <id>`, replug |
| `usbipd attach`: *Device busy (exported)* | Windows' Apple drivers hold the phone | Do not force it; use the route above |
| `There are no current IOS devices on this team matching the provided device IDs` | Apple had not finished registering the phone | Build again a minute later |
| `Property missing a default value (from macro 'Entry')` | On Linux the SwiftUI `@Entry` macro wants an optional's `= nil` written out | Write `= nil` |
| The log ends `error: Build failed`, but the command "succeeded" | A pipe hides the exit code | `build.sh` looks for `[Verifying] 100%` instead |
| Every Windows line says OK, and Ubuntu sees no phone | A firewall rule tied to an old WSL adapter | `Set-NetFirewallRule -DisplayName 'WSL to Apple usbmuxd' -InterfaceAlias Any -LocalAddress 172.16.0.0/12` (*admin*) |
| Ubuntu sees no phone after a restart | The WSL address changed, or Ubuntu was not running | `check.ps1` prints the new `netsh` lines |
| `build.sh` prints nothing at all, and even `wsl -l -v` hangs | WSL itself is stuck | The skill's "Nothing prints: WSL itself is stuck" |
| `xtool launch`: `DebugserverClient.Error.unknown` | Launching needs the developer disk image, which does not mount over this route | Open the app on the phone; the install itself works |
| A script dies on `$'\r': command not found` | Windows line endings in a `.sh` | The folder's `.gitattributes` keeps them Unix: `git add --renormalize .`, then check the files out again |
| The app looks like an older iOS | The SDK version in the binary | [The current design](#the-current-design) |
| The app will not open after a week | A free Apple ID's 7-day profile | Build again |

## Why not usbipd

Passing the USB device into WSL reaches the phone, then drops it every time xtool starts sending the app (xtool
#19). Binding it also takes the phone from Windows, so Apple Devices and photo import stop seeing it.

## What Claude can and cannot do here

- **Can:** build for iOS (a real compile against the iOS SDK), install, read the phone's log and crash reports,
  run the unit tests that work on Linux.
- **Cannot:** see the phone's screen or tap it (`idevicescreenshot` answers "Invalid service" on iOS 17 and later),
  launch the app, run UI tests, or type the Apple ID password.
