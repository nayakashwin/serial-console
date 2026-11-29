# Serial Console

A small Tkinter desktop app for talking to an Arduino — or any USB serial
device — from a Linux desktop. It works as a **monitor** (everything the board
prints appears live in a scrolling log) and as a **request/response tool**
(type a command, hit Send, watch the reply land in the same log).

Tested on Debian 13 with Python 3.13 against an Arduino-compatible board and an
ESP32 NodeMCU v3 sharing the same USB bus.

## Features

- Automatic port detection: lists `/dev/ttyUSB*` and `/dev/ttyACM*`, and tags
  the ESP32's CP2102 bridge so you can tell boards apart
- Baud selector, defaulting to 115200
- Live receive log with timestamps, colour-coded TX/RX lines, and
  non-printable bytes rendered as `<ff>` instead of garbage
- Send box with escape sequences: `\n`, `\r`, `\t`, `\xNN`
- One-click Connect/Disconnect; port and baud lock while connected
- RX/TX byte counters, Clear and Save log buttons
- Log trimming so long sessions do not eat memory

## Requirements

- Linux with an X11 desktop
- Python 3 with `tkinter` and `pyserial`
- Your user in the `dialout` group for serial access

On Debian/Ubuntu:

```sh
sudo apt-get install -y python3-tk python3-serial
sudo usermod -aG dialout "$USER"   # log out and back in afterwards
```

## Install

```sh
git clone https://github.com/nayakashwin/serial-console.git
cd serial-console
./install.sh          # installs into ~/.local
```

That puts the launcher at `~/.local/bin/serial-console` and adds a menu entry.
Make sure `~/.local/bin` is on your `PATH` (it is on most desktop distros).

You can also run it straight from the checkout without installing:

```sh
./serial-console
```

## Usage

Start it from a terminal or the applications menu:

```sh
serial-console                 # default port, 115200 baud
serial-console --port /dev/ttyACM0
serial-console --baud 9600
serial-console --help
```

1. Plug the board in and press **Refresh** if it was connected after launch.
2. Pick the port and baud rate, then press **Connect**. Opening the port
   resets most Arduino boards — that is normal.
3. Watch incoming data in the **Received** pane; check **Auto-scroll** to keep
   the newest lines in view.
4. Type a command in the **Send** box and press **Send** (or Enter). The box
   clears after each send so you can type the next one. Enable
   **Append newline (\n)** unless your sketch parses raw bytes — most Arduino
   sketches that use `Serial.readStringUntil('\n')` need it.
5. Press **Disconnect** when done; **Save log…** writes the received pane to a
   text file.

### Escape sequences

The Send box interprets C-style escapes, so `\r\n` sends a carriage return and
line feed, and `\x41` sends the byte `0x41` (`A`). To send a literal backslash,
type `\\`.

### Finding the right port

| Device | Usually appears as |
|---|---|
| Arduino Uno (official) | `/dev/ttyACM0` |
| Uno/Pro Mini clone (CH340, CH9102) | `/dev/ttyUSB0`, `/dev/ttyUSB1` |
| ESP32 with CP2102 bridge | `/dev/ttyUSB0`, tagged `[ESP32]` in the list |

The app never preselects the `[ESP32]` port when another serial device is
present.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Permission denied` on connect | `sudo usermod -aG dialout "$USER"`, then log out and back in |
| Port missing from the list | Press **Refresh**; unplug and replug the board |
| `Device or resource busy` | Another program (serial monitor, another instance) holds the port — close it |
| Nothing in the Received pane | Check the baud rate matches your sketch; try 9600 |
| Garbled text | Wrong baud rate on either side |
| Board resets on connect | Expected: opening the port toggles DTR/RTS |

## License

MIT — see [LICENSE](LICENSE).
