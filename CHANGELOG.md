# Changelog

## 0.7.0
- No SWR reading (voice or tone) while transmitting in SSB, which made the speech stutter. Data modes are still measured; `medir_em_ssb = sim` restores the old behaviour.
- New key A: speaks the ALC level (peak of the last 3 s in TX, or of the last transmission).

## 0.6.2
- TS-480 SWR calibration measured on a real radio (raw 1 = 1.1, 4 = 1.6, 7 = 3.0).
- Window shows the raw meter value and the radio model; each TX reading is logged.

## 0.6.1
- Kenwood TS-480: separate SWR calibration table (its RM meter uses a smaller scale than the TS-590), picked automatically from the radio ID. Provisional values.

## 0.6.0
- Hold the space bar to transmit (FM, low power) and measure SWR; previous mode and power are restored on release. 15 s safety limit.
- Enter now repeats the last SWR value.
- Credits: "by CT2IEP" in the window, spoken at start-up and in the `.exe` properties.

## 0.5.0
- Status window (green/red connection dot, radio settings, big SWR text).
- Portuguese (Portugal) OneCore voices (Microsoft Helia) are picked automatically.
- `--vozes` voice diagnostic.

## 0.4.0
- Voice-guided setup with radio auto-detection (Kenwood, Yaesu, Icom).

## 0.3.0
- Direct Yaesu (new CAT) and Icom (CI-V) support, `--teste` mode.

## 0.1.0
- First version: Kenwood CAT and Hamlib, spoken SWR and tone.
