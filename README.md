# talking-swr-meter

**A spoken SWR meter for blind and visually impaired radio amateurs.**
Hold the space bar: the radio transmits a low-power carrier and the PC speaks the SWR out loud, with a tone that rises in pitch as the SWR gets worse.

*by CT2IEP*

> The program's interface and voice are in **Portuguese (Portugal)**. See [LEIAME.txt](LEIAME.txt) for the full user guide in Portuguese.

---

## Features

- **Hold space to measure:** while the space bar is held, the program switches the radio to FM, lowers the power (10 W by default) and keys TX. On release it returns to RX and restores the previous mode and power. A 15 s safety limit stops TX even if the key stays pressed.
- **Spoken SWR** ("S W R 1,3") every 2.5 s through Windows text-to-speech (SAPI / OneCore voices), plus a continuous tone. A low tone means a good SWR and a high tone a bad one. Above 3:1 the reading starts with "Atenção" (warning).
- **Manual TX also works:** if the operator keys the radio by hand (TUNE, CW, FM), the program measures and announces too.
- **Silent in SSB:** voice peaks give no usable SWR, so nothing is measured in LSB/USB. Data modes are still measured (`medir_em_ssb` in `config.ini` overrides this).
- **ALC on demand:** press A to hear the ALC peak of the last 3 seconds while transmitting, or of the last transmission.
- **Voice-guided setup:** a spoken menu on first run, driven by number keys, auto-detects the radio on all COM ports. No need to edit the `.ini` file.
- **Small status window:** green or red dot for connected or disconnected, radio, port and big SWR text, for a sighted helper. The window title also carries the status, so NVDA and JAWS read it.
- **Single `.exe`:** no Python install needed on the user's PC.

## Supported radios

| Backend   | Radios                                                | Protocol            |
|-----------|-------------------------------------------------------|---------------------|
| `kenwood` | TS-590S/SG, TS-480, TS-2000, TS-890, TS-990           | Kenwood CAT         |
| `yaesu`   | FTDX101D/MP, FTDX10, FT-710, FT-991A                  | Yaesu "new CAT"     |
| `icom`    | IC-7300, IC-7610, IC-705, IC-9700                     | CI-V                |
| `hamlib`  | any radio whose Hamlib driver reads SWR               | `rigctld` (TCP)     |

Hamlib is **only** needed for the `hamlib` backend.

## Keys

| Key                | Action                                   |
|--------------------|------------------------------------------|
| Space (hold)       | TX with carrier and measure SWR          |
| Enter              | Repeat the last SWR value                |
| A                  | Speak the ALC level (recent peak)        |
| T                  | Tone on/off                              |
| V                  | Voice on/off                             |
| C                  | Voice-guided setup                       |
| H                  | Spoken help                              |
| Esc                | Quit                                     |

## Install (end user)

1. Download **`SWR_Falado.exe`** from [Releases](../../releases) and put it in a folder of its own in your user profile (for example `Documents\SWR_Falado`). Do not use `Program Files`, because the program writes `config.ini` and its log next to itself. The `.exe` is all you need: `config.ini` is created by the voice-guided setup on first run.
2. Optional: `SWR_Falado.zip` also includes a commented `config.ini`, the Portuguese guide and `criar_atalho.bat`, which creates a desktop shortcut with the hotkey **Ctrl+Alt+S**.
3. Add the Portuguese voice: Settings → Time & language → Speech → Manage voices → Add voices → Portuguese (Portugal), which installs "Microsoft Helia".
4. Connect the radio by USB and press Ctrl+Alt+S. The spoken menu opens: press **1** to search for the radio, then **Enter** to save.

⚠️ **Using a linear amplifier?** Check `potencia_w` in the `[tx]` section of `config.ini` before using the space bar.

## Build from source

You need Windows and Python 3.9 or later.

```bat
build_exe.bat
```

The build produces `dist\SWR_Falado.zip`, containing the `.exe` (with Python, pyserial and pywin32 bundled), `config.ini`, `LEIAME.txt` and `criar_atalho.bat`.

Pushing a tag such as `v0.6.0` also builds `SWR_Falado.exe` and `SWR_Falado.zip` on GitHub Actions and attaches both to a Release.

Run from source:

```bat
pip install pyserial pywin32
python swr_falado.py              :: window
python swr_falado.py --teste      :: console: PTT, raw meter value and SWR (calibration)
python swr_falado.py --vozes      :: list and test all installed voices
python swr_falado.py --configurar :: voice-guided setup
```

## Calibration

Radios report the SWR meter as a raw bar value, not the actual SWR. The default conversion tables come from [Hamlib](https://github.com/Hamlib/Hamlib) and are approximate. To calibrate:

1. Run `--teste` with known loads (50 Ω = 1.0, 100 Ω = 2.0, 150 Ω = 3.0).
2. Adjust the `calibracao` line for your radio in `config.ini`, as `raw:SWR` pairs.

## Contributing

Issues and pull requests are welcome, especially tested calibration tables and CAT details for radios the author could not test.

## License

[MIT](LICENSE). By CT2IEP.

SWR calibration values are adapted from the Hamlib project (LGPL).

---

### Português

**SWR Falado** é um medidor de SWR falado para radioamadores invisuais. Mantendo a barra de espaço premida, o rádio transmite uma portadora em FM a baixa potência e o PC diz o SWR em voz alta. Ao largar, o rádio volta a RX e o modo e a potência anteriores são repostos.

O guia completo está em [LEIAME.txt](LEIAME.txt). 73 de CT2IEP.
