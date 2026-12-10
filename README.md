# Pocket Desk

Control your Windows PC from your phone's browser, privately, over [Tailscale](https://tailscale.com).
No app store, no account, no cloud relay: a small Python program on the PC streams the screen
to your phone and turns your touches into mouse and keyboard input.

- **Trackpad mode** modelled on a MacBook trackpad: a smooth speed curve, momentum scrolling,
  smart zoom, and a zoomed view that glides to keep the pointer in sight. Or **touch mode**:
  tap where you want to click.
- Phone keyboard types on the PC (any language), plus a toolbar of keys and shortcuts that you
  can reorder and trim.
- **Next app** steps through every open window (Alt+Tab only flips between the last two).
- **More than one screen?** 🖥 switches between them, and Next app follows an app to its screen.
- Works from a laptop's browser too: the mouse, scrolling and the keyboard go straight to the PC.
- **Shared clipboard**: copy on the PC, paste on your phone or laptop, and the other way.
  Pictures copied on the PC (screenshots) come over too.
- **File transfer**: download files you copy on the PC; send files to the PC by picking them,
  dropping them on the page or pasting them.
- **Sound**: hear what the PC plays, on your phone or laptop.
- Add it to your Home Screen and it runs full-screen like an app.
- Reachable only from your own Tailscale network, behind a password.

Tested on Windows 11 with an iPhone (Safari and Brave). Android browsers should work but are
untested. Laptop use was checked in a Chromium-based browser on Windows; Macs, Safari and
Firefox are untested.

## How it works

```
 phone browser  ──(Tailscale, encrypted)──>  http://100.x.x.x:8765  ──>  pocket_desk.py on your PC
   touches, keys  ─────────────────────────────────────────────────────>  Windows SendInput
   screen (JPEG frames) + pointer position  <──────────────────────────  screen capture
```

Pocket Desk listens only on the PC itself (`127.0.0.1`) and on the PC's Tailscale address
(`100.x.x.x`). Nothing is opened to your Wi-Fi or the internet.

## Requirements

- Windows 10 or 11
- [Tailscale](https://tailscale.com/download) on the PC **and** on the phone, signed in to the
  same Tailscale network
- Python 3.12 or newer

The installer adds Python and Tailscale to the PC with winget if they're missing.

## Install

On the PC, open **PowerShell** (Start menu → type "PowerShell") and run:

```powershell
irm https://raw.githubusercontent.com/yuiya-dev/pocket-desk/main/install.ps1 | iex
```

Or ask an AI assistant that can run commands on your PC, such as Claude Code:
*"Install https://github.com/yuiya-dev/pocket-desk for me."*

The installer ([install.ps1](install.ps1), then [setup.ps1](setup.ps1); both short, worth a read):

- puts Pocket Desk in `%LOCALAPPDATA%\Pocket Desk`,
- installs Python 3.13 and Tailscale with winget if they're missing (Windows asks you to allow
  the Tailscale install),
- makes Pocket Desk start whenever you log into Windows (Task Scheduler task "Pocket Desk"),
  and starts it.

Run it again any time to update; your password and settings are kept.

Then, yourself:

1. **Choose a password** on the page that opens on the PC. The page then shows the phone
   address (`http://100.x.x.x:8765`) and a QR code.
2. **Sign in to Tailscale** on the PC (its icon is by the clock), and install Tailscale on the
   phone, signed in with the same account.
3. On the phone, scan the QR code or open the address, and log in. Then make it an app icon:
   iPhone (Safari) **Share → Add to Home Screen**; Android (Chrome) **⋮ → Add to Home screen**.

Phones stay logged in for 30 days, or until the password is changed. To change the password
or see the address again, open <http://127.0.0.1:8765> on the PC.

**From a download or clone instead:** put the folder somewhere permanent and run
`powershell -ExecutionPolicy Bypass -File setup.ps1` in it. It does the same, from that folder.

### Notes for AI assistants

If someone asks you to install this repository for them:

- It runs on Windows 10/11 only. Run the one-line command above in PowerShell: it needs no
  input, and running it again is safe. If you have already cloned the repository,
  `powershell -ExecutionPolicy Bypass -File setup.ps1` in the clone does the same from there.
- If Tailscale has to be installed, Windows shows an admin prompt that the person approves.
- Leave the rest to the person: signing in to Tailscale on the PC and the phone, and choosing
  the Pocket Desk password on the setup page (`http://127.0.0.1:8765`, which only works on the
  PC). Don't pick, type or store the password for them.
- The setup ends by printing what is left for them to do. Pass that on.

## Phone controls

The first toolbar button switches between **🖱 Trackpad** (default, precise) and **👆 Touch**.

| Gesture | Trackpad mode | Touch mode |
|---|---|---|
| Slide one finger | Moves the pointer (slow = fine, fast = far) | Click-and-drag |
| Tap | Click where the pointer is (tap twice = double click) | Click where you tap |
| Two-finger tap | Right click | Right click |
| Hold, then slide | Drag (select text, move windows) | — |
| Hold, release | Right click | Right click |
| Two-finger drag | Smooth scroll that glides after a flick | Same |
| Swipe on the right-edge strip (▲ ▼) | Scroll with one finger | Same |
| Two-finger double-tap | Zoom in around the pointer / back out | Same, around your fingers |
| Pinch | Zoom | Zoom |

### Toolbar

- **🎚 Speed**: trackpad speed, 0.3x to 3x.
- **🔍**: cycles 1x → 2x → 3x zoom around the pointer, following it as it moves. Zoomed in
  (this way or by pinching), the PC sends a sharper picture, so small text stays readable.
- **Next app ⇥**: brings the next open window to the front and shows its name, e.g. "3/5 Notepad".
  Minimized windows are restored. If the window is on the PC's other screen, the picture
  switches to that screen.
- **🖥 1/2**: on a PC with two or more screens, shows the next one (left to right). Pocket Desk
  starts on the main screen. A screen plugged in or unplugged shows up by itself.
- **⌨**: the phone keyboard, typing on the PC.
- **📋**: the clipboard card (see [Clipboard](#clipboard)).
- **📁**: send files to the PC (see [Files](#files)).
- **🔇 Sound**: plays the PC's sound here (see [Sound](#sound)).
- Enter, ⌫, Esc, Tab, arrows, Copy, Paste, Undo, Win, Close (Alt+F4), Log out.

**Customize it:** long-press any toolbar button to open **Toolbar order**. The list runs top to
bottom = left to right: **Hide / Show** takes a button off the toolbar or brings it back (the
last visible one can't be hidden, so the card stays reachable), **⤒** sends one to the front,
**↑ ↓** move it a step. **Reset** restores the original toolbar.

Toolbar order, hidden buttons, mode, speed and zoom are saved on the phone and survive a
refresh. (Safari and a Home Screen app keep separate copies.)

## From a laptop or desktop

Open the same phone address in the other computer's browser. That computer needs Tailscale,
signed in to the same account. It can run Windows, macOS or anything else with a modern
browser; the PC being controlled is still Windows.

- **Mouse:** points straight at the picture (in either mode). Left, right and middle click,
  double-click and drag work as on the PC, and Shift, Ctrl or Alt held during a click go with
  it. The back and forward buttons act as the browser's back and forward on the PC.
- **Scrolling:** the wheel and two-finger touchpad scrolling scroll the PC; Shift + wheel
  scrolls sideways.
- **Zoom:** pinch on the touchpad, or Ctrl + wheel, zooms the picture (not the PC).
- **Sharpness:** in a big browser window the picture comes at the PC screen's full
  resolution, rather than shrunk to phone size.
- **Keyboard:** keys and shortcuts go to the PC as you press them (Ctrl+C, Ctrl+S, F5,
  Shift+Enter...). On a Mac, ⌘ acts as Ctrl.
- **Kept by the laptop itself:** a few shortcuts are handled by the laptop and its browser
  before the page sees them: Alt+Tab, the Windows key and usually Ctrl+W / T / N (⌘Tab, ⌘Q
  and ⌘W on a Mac). Alt+F4 on a Windows laptop closes the browser. Use the toolbar's
  **Next app**, **Win** and **Close** buttons for those.
- **Chinese and other input-method languages:** click **⌨** and type in its box, where the
  input method can work.
- **Clipboard:** text copied on the PC is copied onto the laptop too, and Ctrl+V (⌘V) pastes
  the laptop's text on the PC. See [Clipboard](#clipboard).
- **Files:** drop files or folders anywhere on the page to send them to the PC, or copy them
  in the laptop's file manager and press Ctrl+V. See [Files](#files).

## Clipboard

Text copied on one side can be pasted on the other, and a picture copied on the PC can be
copied or saved on your phone or laptop. (Files: see [Files](#files).)

**PC → your phone or laptop**

- **Laptop:** copy on the PC as usual (Ctrl+C, right-click → Copy, the toolbar's Copy) and it's
  on the laptop's clipboard a moment later, with a short "Copied to this computer too" note.
- **Phone:** after you copy on the PC, a **Copied on the PC** pop-up appears above the toolbar.
  Tap **Copy to phone**, then paste in any app on the phone.

**Your phone or laptop → PC**

- **Laptop:** press **Ctrl+V** (⌘V on a Mac). If you've been in another app since the PC last
  copied, the laptop's text is put on the PC's clipboard and pasted; otherwise the PC pastes
  its own clipboard (so pictures and formatted text copied on the PC still paste as they are).
  Shift+Insert and Ctrl+Shift+V work the same way.
- **Phone:** open **📋**, paste (long-press → Paste) or type in **Send to the PC**, and tap
  **Paste on PC**. It lands wherever the PC's text cursor is. **Copy to PC** only puts it on
  the PC's clipboard.

The **📋** card also shows what's on the PC's clipboard right now, with a **Copy to this phone**
(or computer) button.

**Pictures copied on the PC** (a screenshot, or **Copy image** in a browser) pop up with a small
preview and a **Download** button. Tap the preview, or open **📋**, to see the picture itself:
on a phone, touch and hold it to **Copy** it or **Save to Photos**; on a laptop, right-click it
and choose **Copy image**. (When an app copies text and a picture together, as spreadsheets
do, the text is what's shared.) Pictures go to the PC as files: see [Files](#files).

Good to know:

- Text a program marks as private, which password managers do for passwords, isn't shared,
  the same way Windows' own clipboard history and cloud sync skip it.
- Clipboard text only goes to phones and laptops that are logged in and connected, and it
  isn't written to the log.
- Up to 500,000 characters at a time.
- The PC's own right-click → Paste, and the toolbar's **Paste** button, paste the PC's
  clipboard. To bring a laptop's text over, use Ctrl+V.
- Checked in a Chromium-based browser (Chrome, Edge, Brave). In Safari or Firefox on a laptop,
  text copied on the PC may come as the pop-up with a **Copy to computer** button instead.

## Files

**PC → your phone or laptop**

Copy files or folders in File Explorer on the PC (Ctrl+C, right-click → Copy, or the toolbar's
**Copy**). A **Copied on the PC** pop-up shows what they are, with a **Download** button; the
**📋** card lists them too. One file downloads as it is; several, or a folder, as one zip.
Downloads only start when you tap, and a phone or laptop can download only what you copied,
never browse the PC.

**Your phone or laptop → PC**

- **📁** (or **Send files to the PC…** in the 📋 card) picks files. On an iPhone that includes
  photos and videos.
- **Laptop:** drop files or whole folders anywhere on the page, or copy them in its file manager
  and press **Ctrl+V** (⌘V) on the page.

A progress bar shows how it's going, with **Stop**. Picked and dropped files are saved in the
PC's **Downloads** folder (a dropped folder keeps its folders inside) and then copied on the
PC, so Ctrl+V there pastes them into a folder, an email or a chat. **Show on PC** opens them in
File Explorer. Files pasted with Ctrl+V are pasted where the PC's cursor is instead, and aren't
kept in Downloads (they wait in a temp folder for a day). A copied picture, such as a
screenshot, pastes as a picture.

Good to know:

- Nothing is ever replaced: a file with a name already in Downloads arrives as
  "name (1).ext". Names are made safe for Windows, and nothing can be saved outside Downloads.
- The PC keeps at least 1 GB of disk free: anything bigger than that allows is refused.
- A file that stops partway (you tapped Stop, or the phone lost signal) is removed, not left
  half-written.
- File names aren't written to the log.
- Empty folders inside a dropped folder aren't sent. Files copied in other apps (attachments
  in Outlook, say) aren't real files on disk, so they aren't offered for download.

## Sound

Tap **🔇 Sound** and it turns to **🔊 Sound**: whatever the PC plays (a video, a call,
notification sounds) plays on your phone or laptop too, about 0.15 seconds behind. Tap it again
to stop.

- It's off until you tap it, because browsers only start sound from a tap or a key press.
  Once on, it stays on: after a refresh it starts again at your first tap.
- It uses about 0.8 Mbit/s while something plays, and nothing while the PC is quiet.
- The PC's own speakers keep playing too. Turn the PC's volume down if you don't want it heard
  in the room (whether that also quiets the sound on your phone depends on the PC's sound
  driver).
- It follows the PC's speakers or headphones: plug in headphones and the sound comes from those.
- The PC records its sound only while a phone or laptop has it on, sends it only to those, and
  never saves it.
- Nothing on an iPhone? Check the silent switch: some iOS versions mute web pages while it's on.

## Settings

`config.json` is created next to `pocket_desk.py` on first run (from `config.example.json`).
Restart Pocket Desk after editing it: run `setup.ps1` again, or log out of Windows and back in.

| Setting | Default | Meaning |
|---|---|---|
| `port` | `8765` | Port to listen on |
| `bind` | `"tailscale"` | `"tailscale"` = this PC + its Tailscale address. `"local"` = this PC only (e.g. behind your own reverse proxy) |
| `fps` | `15` | Frames per second sent to the phone (max 30) |
| `jpeg_quality` | `60` | 1–95; higher is sharper but uses more data |
| `max_width` | `1280` | Frames are scaled down to this width (but see `sharp`) |
| `sharp` | `true` | A phone zoomed in, or a laptop with a big window, gets a sharper picture: up to the screen's own width (2560 at most). Uses more data. `false` = always `max_width` |
| `keep_awake` | `true` | Stop Windows going to sleep while Pocket Desk runs |
| `session_days` | `30` | How long a phone stays logged in |
| `phone_url` | (auto) | Address to show on the setup page, if the automatic one is wrong |

`password` and `secret` are written by Pocket Desk itself. Don't share `config.json`.

## Security

Anyone who can reach the page **and** knows the password has full control of your PC, so:

- **Use a strong password.** It's stored only as a PBKDF2-SHA256 hash (600,000 iterations).
  After 5 wrong passwords from one address, that address is locked out for 5 minutes.
- **It's only reachable through Tailscale.** By default Pocket Desk listens on `127.0.0.1`
  and the PC's Tailscale address only. Use Tailscale's access controls if you share your
  tailnet with other people.
- **The connection is plain HTTP inside Tailscale's encrypted tunnel.** Don't set `bind` to
  a Wi-Fi/LAN or public address, or expose the port to the internet: your password and screen
  would travel unencrypted.
- The password can only be set or changed from a browser on the PC itself. Changing it logs
  out every phone.
- Login cookies are signed (HMAC-SHA256), `HttpOnly` and `SameSite=Strict`; requests from
  other websites are rejected.

Found a security problem? See [SECURITY.md](SECURITY.md).

## Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Pocket Desk\setup.ps1" -Uninstall
```

This stops Pocket Desk and removes the auto-start task. Then delete the
`%LOCALAPPDATA%\Pocket Desk` folder. (Installed from a download or clone? Run
`setup.ps1 -Uninstall` in that folder instead, then delete it.) Python and Tailscale stay
installed; remove them in **Settings → Apps** if you don't need them.

## Troubleshooting

- **The phone page doesn't load.** Check Tailscale is on, on both devices, in the same
  network. If <http://127.0.0.1:8765> works on the PC but the phone can't connect, Windows
  Firewall is blocking it: allow inbound TCP port 8765 on the Tailscale network.
- **The setup page says the phone address isn't ready.** Tailscale isn't connected on the PC
  yet; Pocket Desk keeps retrying and starts listening once it is.
- **"Locked out".** Too many wrong passwords; wait 5 minutes.
- **Clicks don't reach a window.** Windows doesn't let normal programs control the lock screen
  or admin (UAC) prompts, or windows of programs running as administrator.
- **Logs** are in `pocket-desk.log` next to `pocket_desk.py` (`%LOCALAPPDATA%\Pocket Desk`
  for the one-line install).

## Limits

- Windows only. Shows one screen at a time (🖥 switches).
- Keep the PC unlocked: the lock screen and UAC prompts can't be controlled.

## Development

Run it in a terminal instead of the background task:

```powershell
.venv\Scripts\python.exe pocket_desk.py --config my-test-config.json
```

With `"dev_phone_view": true` in a test config, a browser on the PC sees the phone pages
instead of the setup page, which makes it easy to test the phone UI on the desktop
(use a different `port` and a narrow window). Don't use it for your real config.

| File | What it does |
|---|---|
| `pocket_desk.py` | Web server: login, setup page, screen streaming, input handling |
| `winput.py` | Windows mouse/keyboard input, window switching, screens, clipboard (ctypes, no extra packages) |
| `wsound.py` | The PC's sound for phones and laptops (Windows loopback recording, ctypes) |
| `static/` | Phone page (`index.html`, `app.js`, `style.css`), login and setup pages, icons |
| `install.ps1` | One-line installer: downloads the latest version, then runs `setup.ps1` |
| `setup.ps1` | Install / update / uninstall (Python and Tailscale if missing, virtual environment, auto-start task) |

## License

[MIT](LICENSE). Not affiliated with Tailscale.
