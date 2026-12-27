# -*- coding: utf-8 -*-
"""
SWR Falado (talking-swr-meter) - medidor de SWR com anuncio por voz e tom,
para operadores invisuais.  by CT2IEP

Funciona em Windows. Liga ao radio por CAT (porta COM) e, enquanto o radio
estiver em TX (portadora fixa; em SSB nao mede), anuncia o SWR por voz (SAPI do Windows) e
emite um tom cujo pitch sobe com o SWR.

Backends (config.ini, [radio] backend =):
  kenwood : CAT Kenwood direto  (TS-590S/SG, TS-480, TS-2000, TS-890, TS-990)
  yaesu   : CAT Yaesu "new CAT" (FTDX101D/MP, FTDX10, FT-710, FT-991A, FT-891)
  icom    : CI-V direto         (IC-7300, IC-7610, IC-705, IC-9700, IC-7851...)
  hamlib  : via rigctld         (qualquer radio suportado pelo Hamlib)

Teclas (na janela do programa):
  Espaco (premido): TX com portadora (FM, potencia baixa) e mede o SWR
  Enter          : repetir o ultimo valor de SWR
  A              : dizer o ALC (maximo recente)
  T              : ligar / desligar o tom
  V              : ligar / desligar a voz
  H              : ajuda falada
  C              : configuracao guiada por voz
  Esc / Q        : sair

Abre uma pequena janela com o estado (verde = ligado, vermelho = sem
ligacao). Opcoes: --consola (sem janela), --configurar, --teste.

Modo de teste (para quem instala, sem voz):
  SWR_Falado.exe --teste      mostra PTT, valor bruto do medidor e SWR

Configuracao: config.ini na mesma pasta do programa.
"""

import configparser
import logging
import math
import os
import queue
import socket
import subprocess
import sys
import threading
import time

VERSION = "0.7.0"
AUTHOR = "CT2IEP"
AUTHOR_SPOKEN = "C T 2 I E P"
IS_WINDOWS = sys.platform.startswith("win")

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")
LOG_PATH = os.path.join(BASE_DIR, "swr_falado.log")

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("swr")


class CommError(Exception):
    """Falha de comunicacao com o radio."""


# --------------------------------------------------------------------------
# Configuracao
# --------------------------------------------------------------------------

DEFAULTS = {
    "radio": {
        "backend": "kenwood",
        "porta": "COM3",
        "baud": "9600",
        "rtscts": "nao",
        "stopbits": "1",
        "rts": "sim",
        "dtr": "nao",
        "configurado": "sim",
    },
    # Tabelas leitura_bruta:SWR (valores do Hamlib, aproximados)
    "kenwood": {
        "calibracao": "0:1.0, 6:1.5, 12:2.0, 18:3.0, 30:10.0",
        # TS-480: escala menor no RM. Medido num TS-480 real (1,1 / 1,6 / 3,0);
        # acima de 3:1 e uma estimativa.
        "calibracao_ts480": "0:1.0, 1:1.1, 4:1.6, 7:3.0, 15:10.0",
        "selecionar_medidor_swr": "sim",
    },
    "yaesu": {
        "calibracao": "0:1.0, 26:1.2, 52:1.5, 89:2.0, 126:3.0, 173:4.0, 236:5.0, 255:25.0",
    },
    "icom": {
        "endereco_civ": "94",
        "calibracao": "0:1.0, 48:1.5, 80:2.0, 120:3.0, 240:6.0",
    },
    "hamlib": {
        "rigctld": "",
        "modelo": "2031",
        "host": "127.0.0.1",
        "porta_tcp": "4532",
        "argumentos_extra": "",
    },
    "audio": {
        "voz": "sim",
        "nome_voz": "",
        "velocidade_voz": "1",
        "volume_voz": "100",
        "prefixo": "S W R",
        "tom": "sim",
        "tom_freq_min": "400",
        "tom_freq_max": "1600",
        "tom_swr_max": "3.0",
        "tom_duracao_ms": "90",
        "tom_durante_voz": "nao",
        "texto_consola": "nao",
    },
    "tx": {
        "espaco_tx": "sim",
        "modo": "FM",
        "alterar_modo": "sim",
        "potencia_w": "10",
        "alterar_potencia": "sim",
        "potencia_max_w": "100",
        "tempo_max_s": "15",
    },
    "medicao": {
        "intervalo_leitura_s": "0.25",
        "intervalo_anuncio_s": "2.5",
        "espera_estabilizar_s": "0.6",
        "media_amostras": "3",
        "alarme_swr": "3.0",
        "anunciar_inicio_tx": "sim",
        "anunciar_fim_tx": "sim",
        "repetir_erro_s": "15",
        "medir_em_ssb": "nao",
    },
}


def load_config():
    cfg = configparser.ConfigParser(inline_comment_prefixes=(";",))
    cfg.read_dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            cfg.read(CONFIG_PATH, encoding="utf-8-sig")
        except configparser.Error as e:
            # ficheiro estragado: nao rebentar, usar valores por omissao
            log.error("config.ini invalido, a usar valores por omissao: %s", e)
            cfg = configparser.ConfigParser(inline_comment_prefixes=(";",))
            cfg.read_dict(DEFAULTS)
            cfg["radio"]["configurado"] = "nao"
    else:
        log.warning("config.ini nao encontrado, a usar valores por omissao")
    return cfg


def as_bool(value):
    return str(value).strip().lower() in ("1", "sim", "s", "yes", "y", "true", "on")


class Calibration:
    """Interpolacao linear leitura_bruta -> SWR."""

    def __init__(self, text):
        pts = []
        for part in text.split(","):
            part = part.strip()
            if part:
                raw, swr = part.split(":")
                pts.append((float(raw), float(swr)))
        pts.sort()
        if not pts:
            raise ValueError("calibracao vazia")
        self.pts = pts

    def __call__(self, raw):
        pts = self.pts
        if raw <= pts[0][0]:
            return pts[0][1]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if raw <= x1:
                return y0 + (y1 - y0) * (raw - x0) / (x1 - x0)
        return pts[-1][1]

    def is_max(self, raw):
        return raw >= self.pts[-1][0]


# --------------------------------------------------------------------------
# Voz e tom
# --------------------------------------------------------------------------

class Speaker:
    """Voz pelo SAPI do Windows (assincrona, interrompe a frase anterior)."""

    SVSF_ASYNC = 1
    SVSF_PURGE = 2

    def __init__(self, cfg, enabled=None):
        a = cfg["audio"]
        self.enabled = as_bool(a["voz"]) if enabled is None else enabled
        self.echo = as_bool(a["texto_consola"])
        self.voice = None
        self.voice_name = None
        self.error = None
        if not IS_WINDOWS:
            self.error = "voz só disponível em Windows"
            return
        if enabled is False:
            return
        try:
            import pythoncom
            import win32com.client  # pywin32
            pythoncom.CoInitialize()  # necessario quando corre numa thread
        except ImportError:
            self.error = "falta o módulo pywin32 (pip install pywin32)"
            log.error(self.error)
            return
        try:
            self.voice = win32com.client.Dispatch("SAPI.SpVoice")
            self._pick_voice(a["nome_voz"].strip())
            self.voice.Rate = int(a["velocidade_voz"])
            self.voice.Volume = int(a["volume_voz"])
            self.voice_name = self.voice.Voice.GetDescription()
        except Exception as e:  # noqa
            self.error = "falha ao iniciar a voz SAPI: %s" % e
            log.error(self.error)
            self.voice = None

    ONECORE = r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices"

    def _all_voices(self):
        """Vozes SAPI 'Desktop' + vozes OneCore (Definicoes > Voz do Windows)."""
        import win32com.client
        tokens, seen = [], set()

        def add(coll):
            for i in range(coll.Count):
                t = coll.Item(i)
                d = t.GetDescription()
                if d not in seen:
                    seen.add(d)
                    tokens.append(t)
        add(self.voice.GetVoices())
        try:
            cat = win32com.client.Dispatch("SAPI.SpObjectTokenCategory")
            cat.SetId(self.ONECORE, False)
            add(cat.EnumerateTokens())
        except Exception as e:
            log.info("Sem vozes OneCore: %s", e)
        return tokens

    @staticmethod
    def _lang(token):
        try:
            # "816", "0816" ou "816;416" -> codigos normalizados sem zeros a esquerda
            return [x.strip().lower().lstrip("0") for x in token.GetAttribute("Language").split(";")]
        except Exception:
            return []

    def _try_set(self, token):
        try:
            self.voice.Voice = token
            log.info("Voz escolhida: %s", token.GetDescription())
            return True
        except Exception as e:
            log.warning("Nao consegui usar a voz %s: %s", token.GetDescription(), e)
            return False

    def _pick_voice(self, wanted):
        tokens = self._all_voices()
        log.info("Vozes disponiveis: %s", [t.GetDescription() for t in tokens])
        if wanted:
            for t in tokens:
                if wanted.lower() in t.GetDescription().lower() and self._try_set(t):
                    return
        # preferir portugues de Portugal (816), depois do Brasil (416)
        for lang in ("816", "416"):
            for t in tokens:
                if lang in self._lang(t) and self._try_set(t):
                    return

    def say(self, text, force=False):
        log.info("VOZ: %s", text)
        if self.echo or self.voice is None:
            print(text, flush=True)
        if not (self.enabled or force) or self.voice is None:
            return
        try:
            self.voice.Speak(text, self.SVSF_ASYNC | self.SVSF_PURGE)
        except Exception as e:  # noqa
            log.error("Erro SAPI: %s", e)

    def speaking(self):
        if self.voice is None:
            return False
        try:
            return self.voice.Status.RunningState == 2
        except Exception:
            return False

    def wait(self, timeout_ms=5000):
        if self.voice is not None:
            try:
                self.voice.WaitUntilDone(timeout_ms)
            except Exception:
                pass


class Tone:
    def __init__(self, cfg):
        a = cfg["audio"]
        self.enabled = as_bool(a["tom"])
        self.fmin = int(a["tom_freq_min"])
        self.fmax = int(a["tom_freq_max"])
        self.swr_max = float(a["tom_swr_max"])
        self.dur = int(a["tom_duracao_ms"])
        self.during_voice = as_bool(a["tom_durante_voz"])

    def freq_for(self, swr):
        x = (swr - 1.0) / max(0.1, self.swr_max - 1.0)
        x = max(0.0, min(1.0, x))
        # escala logaritmica: diferencas pequenas perto de 1:1 ouvem-se melhor
        return int(self.fmin * math.pow(self.fmax / self.fmin, x))

    def beep(self, swr):
        if not self.enabled:
            return
        f = self.freq_for(swr)
        if IS_WINDOWS:
            import winsound
            try:
                winsound.Beep(f, self.dur)
            except RuntimeError:
                pass
        else:
            time.sleep(self.dur / 1000.0)


# --------------------------------------------------------------------------
# Backends de radio
#   Cada backend tem: open(), close(), get_ptt() -> bool,
#   get_swr() -> float|None, swr_is_max(swr) -> bool, describe(), last_raw
# --------------------------------------------------------------------------

def port_name_spoken(port):
    return port.upper().replace("COM", "COM ")


class SerialRig:
    """Base para backends com porta serie."""

    name = "Radio"

    def __init__(self, cfg):
        r = cfg["radio"]
        self.port = r["porta"].strip()
        self.baud = int(r["baud"])
        self.rtscts = as_bool(r["rtscts"])
        self.stopbits = int(r["stopbits"])
        self.rts = as_bool(r["rts"])
        self.dtr = as_bool(r["dtr"])
        self.ser = None
        self.last_raw = None
        self.cal = None

    def describe(self):
        return "%s na porta %s" % (self.name, port_name_spoken(self.port))

    def open(self):
        import serial
        self.close()
        try:
            s = serial.Serial()
            s.port = self.port
            s.baudrate = self.baud
            s.bytesize = 8
            s.parity = "N"
            s.stopbits = serial.STOPBITS_TWO if self.stopbits == 2 else serial.STOPBITS_ONE
            s.timeout = 0.3
            s.rtscts = self.rtscts
            # definir antes de abrir, para nao haver um impulso que ponha o radio em TX
            if not self.rtscts:
                s.rts = self.rts
            s.dtr = self.dtr
            s.open()
            self.ser = s
        except Exception as e:
            raise CommError(str(e))
        self.ser.reset_input_buffer()
        self.on_open()

    def on_open(self):
        pass

    def close(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None

    def swr_is_max(self, swr):
        return self.last_raw is not None and self.cal.is_max(self.last_raw)


class AsciiCatRig(SerialRig):
    """Base para CAT em texto terminado por ';' (Kenwood, Yaesu new CAT)."""

    def _read_token(self, deadline):
        buf = b""
        while time.time() < deadline:
            c = self.ser.read(1)
            if not c:
                continue
            if c == b";":
                return buf.decode("ascii", "replace")
            buf += c
        return None

    def _send(self, cmd):
        if self.ser is None:
            raise CommError("porta fechada")
        try:
            self.ser.write(cmd.encode("ascii"))
        except Exception as e:
            raise CommError(str(e))

    def _query(self, cmd, prefix, collect_more=False):
        self._send(cmd)
        found = []
        try:
            deadline = time.time() + 0.6
            while time.time() < deadline:
                tok = self._read_token(deadline)
                if tok is None:
                    break
                if tok.startswith(prefix):
                    found.append(tok)
                    if not collect_more:
                        break
                    deadline = time.time() + 0.08  # mais respostas seguidas?
                elif tok == "?":
                    break
        except Exception as e:
            raise CommError(str(e))
        if not found:
            raise CommError("sem resposta a " + cmd)
        return found

    def on_open(self):
        # confirma que ha radio a responder e guarda o modelo (ex.: ID020)
        self.radio_id = self._query("ID;", "ID")[0][2:]
        log.info("Radio respondeu ID%s", self.radio_id)


class KenwoodRig(AsciiCatRig):
    """IF; para estado TX, RM; para medidor (escala 0-30)."""

    name = "Kenwood"

    def __init__(self, cfg):
        super().__init__(cfg)
        k = cfg["kenwood"]
        self.select_meter = as_bool(k["selecionar_medidor_swr"])
        self.cal_default = Calibration(k["calibracao"])
        self.cal_ts480 = Calibration(k["calibracao_ts480"])
        self.cal = self.cal_default
        self._meter_selected = False

    def on_open(self):
        super().on_open()
        self._meter_selected = False
        # cada modelo tem uma escala diferente no comando RM
        if self.radio_id == "020":
            self.name = "Kenwood TS-480"
            self.cal = self.cal_ts480
        else:
            self.name = "Kenwood"
            self.cal = self.cal_default
        log.info("Calibracao em uso: %s", self.cal.pts)

    def get_ptt(self):
        tok = self._query("IF;", "IF")[0]
        # IF + P1(11) P2(5) P3(5) P4 P5 P6 P7(2) P8 -> P8 (TX/RX) no indice 28
        if len(tok) <= 28:
            raise CommError("resposta IF curta: " + tok)
        return tok[28] == "1"

    def get_swr(self):
        if self.select_meter and not self._meter_selected:
            self._send("RM1;")
            self._meter_selected = True
            time.sleep(0.05)
        # TS-590S: devolve o medidor selecionado; TS-590SG: RM1..;RM2..;RM3..;
        toks = self._query("RM;", "RM", collect_more=True)
        for t in toks:
            if len(t) >= 7 and t[2] == "1":
                self.last_raw = int(t[3:7])
                return self.cal(self.last_raw)
        self._meter_selected = False
        return None

    def is_ssb(self):
        """True em LSB/USB de voz (os modos de dados nao contam)."""
        rid = getattr(self, "radio_id", None)
        if rid in ("022", "024"):  # TS-990 / TS-890: OM0 (os dados tem codigos proprios)
            return self._query("OM0;", "OM0")[0][3:] in ("1", "2")
        if self.get_mode() not in ("1", "2"):
            return False
        if rid in ("021", "023"):  # TS-590S/SG: USB/LSB com DATA ligado
            return self._query("DA;", "DA")[0][2:] != "1"
        return True

    def get_alc(self):
        """ALC em % da escala do medidor, ou None."""
        def find():
            for t in self._query("RM;", "RM", collect_more=True):
                if len(t) >= 7 and t[2] == "3":
                    return int(t[3:7])
            return None
        raw = find()
        if raw is None:  # o radio so devolve o medidor selecionado
            self._send("RM3;")
            time.sleep(0.05)
            try:
                raw = find()
            finally:
                self._meter_selected = False
                if self.select_meter:
                    self._send("RM1;")
                    self._meter_selected = True
        if raw is None:
            return None
        full = 20 if getattr(self, "radio_id", None) == "020" else 30
        return min(100, int(round(100.0 * raw / full)))

    # --- TX pela barra de espaco ---
    MODES = {"FM": "4", "AM": "5", "CW": "3"}

    def get_mode(self):
        return self._query("MD;", "MD")[0][2:]

    def set_mode(self, mode):
        self._send("MD%s;" % mode)

    def get_power_raw(self):
        return int(self._query("PC;", "PC")[0][2:5])

    def set_power_raw(self, raw):
        self._send("PC%03d;" % int(raw))

    def watts_to_raw(self, w, pmax):
        return max(5, int(round(w)))

    def set_tx(self, on):
        self._send("TX0;" if on else "RX;")


class YaesuRig(AsciiCatRig):
    """Yaesu new CAT: TX; (TX0/TX1/TX2) e RM6; (SWR, 0-255)."""

    name = "Yaesu"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.cal = Calibration(cfg["yaesu"]["calibracao"])

    def get_ptt(self):
        tok = self._query("TX;", "TX")[0]
        if len(tok) < 3:
            raise CommError("resposta TX curta: " + tok)
        return tok[2] in ("1", "2")

    def get_swr(self):
        tok = self._query("RM6;", "RM6")[0]
        digits = tok[3:6]
        if len(digits) != 3 or not digits.isdigit():
            return None
        self.last_raw = int(digits)
        return self.cal(self.last_raw)

    def is_ssb(self):
        return self.get_mode() in ("1", "2")  # LSB, USB (DATA tem codigos proprios)

    def get_alc(self):
        digits = self._query("RM4;", "RM4")[0][3:6]
        if len(digits) != 3 or not digits.isdigit():
            return None
        return int(round(100.0 * int(digits) / 255))

    # --- TX pela barra de espaco (MD0x: 4=FM, 5=AM, 3=CW-U) ---
    MODES = {"FM": "4", "AM": "5", "CW": "3"}

    def get_mode(self):
        return self._query("MD0;", "MD0")[0][3:]

    def set_mode(self, mode):
        self._send("MD0%s;" % mode)

    def get_power_raw(self):
        return int(self._query("PC;", "PC")[0][2:5])

    def set_power_raw(self, raw):
        self._send("PC%03d;" % int(raw))

    def watts_to_raw(self, w, pmax):
        return max(5, int(round(w)))

    def set_tx(self, on):
        self._send("TX1;" if on else "TX0;")


class IcomRig(SerialRig):
    """Icom CI-V: 1C 00 (estado TX) e 15 12 (medidor SWR, 0-255 em BCD)."""

    name = "Icom"
    CTRL = 0xE0

    def __init__(self, cfg):
        super().__init__(cfg)
        i = cfg["icom"]
        self.addr = int(i["endereco_civ"].strip().replace("0x", ""), 16)
        self.cal = Calibration(i["calibracao"])

    def _read_frame(self, deadline):
        buf = bytearray()
        while time.time() < deadline:
            c = self.ser.read(1)
            if not c:
                continue
            b = c[0]
            if not buf and b != 0xFE:
                continue
            buf.append(b)
            if b == 0xFD:
                return bytes(buf)
        return None

    def _civ(self, payload, expect=None):
        """Envia payload CI-V. expect=None: espera OK (FB); senao devolve os
        dados que vem a seguir ao prefixo 'expect' na resposta."""
        if self.ser is None:
            raise CommError("porta fechada")
        frame = bytes([0xFE, 0xFE, self.addr, self.CTRL]) + bytes(payload) + b"\xfd"
        what = " ".join("%02X" % b for b in payload)
        try:
            self.ser.write(frame)
            deadline = time.time() + 0.6
            while time.time() < deadline:
                f = self._read_frame(deadline)
                if f is None:
                    break
                body = f.lstrip(b"\xfe")
                # body: para, de, cmd, ..., FD  (ignora o eco da nossa trama)
                if len(body) < 4 or body[0] != self.CTRL or body[1] != self.addr:
                    continue
                if body[2] == 0xFA:
                    raise CommError("radio respondeu NG a " + what)
                if expect is None:
                    if body[2] == 0xFB:
                        return b""
                    continue
                n = len(expect)
                if bytes(body[2:2 + n]) == bytes(expect):
                    return body[2 + n:-1]
        except CommError:
            raise
        except Exception as e:
            raise CommError(str(e))
        raise CommError("sem resposta CI-V a " + what)

    def _cmd(self, cmd, sub):
        return self._civ(bytes([cmd, sub]), bytes([cmd, sub]))

    def is_ssb(self):
        if self.get_mode()[0] not in (0x00, 0x01):  # LSB, USB
            return False
        try:
            data = self._cmd(0x1A, 0x06)  # modo DATA
        except CommError:
            return True  # radio sem modo DATA
        return not (data and data[0])

    def get_alc(self):
        data = self._cmd(0x15, 0x13)
        if len(data) < 2:
            return None
        h = "%02X%02X" % (data[0], data[1])
        if not h.isdigit():
            return None
        return min(100, int(round(100.0 * int(h) / 120)))  # 120 = fim da zona ALC

    # --- TX pela barra de espaco ---
    MODES = {"FM": (0x05, 0x01), "AM": (0x02, 0x01), "CW": (0x03, 0x01)}

    def get_mode(self):
        data = self._civ(b"\x04", b"\x04")
        return (data[0], data[1] if len(data) > 1 else 0x01)

    def set_mode(self, mode):
        self._civ(bytes([0x06, mode[0], mode[1]]))

    def get_power_raw(self):
        data = self._civ(b"\x14\x0a", b"\x14\x0a")
        return int("%02X%02X" % (data[0], data[1]))

    def set_power_raw(self, raw):
        bcd = "%04d" % max(0, min(255, int(raw)))
        self._civ(bytes([0x14, 0x0A, int(bcd[:2], 16), int(bcd[2:], 16)]))

    def watts_to_raw(self, w, pmax):
        return int(round(255.0 * w / max(1.0, pmax)))

    def set_tx(self, on):
        self._civ(bytes([0x1C, 0x00, 0x01 if on else 0x00]))

    def on_open(self):
        self.get_ptt()

    def get_ptt(self):
        data = self._cmd(0x1C, 0x00)
        return bool(data) and data[0] == 0x01

    def get_swr(self):
        data = self._cmd(0x15, 0x12)
        if len(data) < 2:
            return None
        h = "%02X%02X" % (data[0], data[1])  # BCD -> "0120"
        if not h.isdigit():
            return None
        self.last_raw = int(h)
        return self.cal(self.last_raw)


class HamlibRig:
    """Usa o rigctld do Hamlib (arrancado pelo programa, se configurado)."""

    def __init__(self, cfg):
        r = cfg["radio"]
        h = cfg["hamlib"]
        self.port = r["porta"].strip()
        self.baud = r["baud"].strip()
        self.exe = h["rigctld"].strip()
        self.model = h["modelo"].strip()
        self.host = h["host"].strip()
        self.tcp_port = int(h["porta_tcp"])
        self.extra = h["argumentos_extra"].split()
        self.proc = None
        self.sock = None
        self.file = None
        self.last_raw = None

    def describe(self):
        return "Hamlib modelo %s na porta %s" % (self.model, port_name_spoken(self.port))

    def _start_daemon(self):
        if not self.exe or (self.proc and self.proc.poll() is None):
            return
        args = [self.exe, "-m", self.model, "-r", self.port, "-s", self.baud,
                "-T", self.host, "-t", str(self.tcp_port)] + self.extra
        flags = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW
        log.info("A arrancar rigctld: %s", args)
        try:
            self.proc = subprocess.Popen(args, creationflags=flags)
        except Exception as e:
            raise CommError("nao consegui arrancar rigctld: %s" % e)
        time.sleep(1.5)

    def open(self):
        self.close()
        self._start_daemon()
        try:
            self.sock = socket.create_connection((self.host, self.tcp_port), timeout=2)
            self.sock.settimeout(1.5)
            self.file = self.sock.makefile("rw", encoding="ascii", newline="\n")
        except Exception as e:
            raise CommError(str(e))
        self.get_ptt()

    def close(self):
        for obj in (self.file, self.sock):
            try:
                if obj:
                    obj.close()
            except Exception:
                pass
        self.file = self.sock = None

    def shutdown(self):
        self.close()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def _cmd(self, cmd):
        if self.file is None:
            raise CommError("sem ligacao ao rigctld")
        try:
            self.file.write(cmd + "\n")
            self.file.flush()
            line = self.file.readline()
        except Exception as e:
            raise CommError(str(e))
        if not line:
            raise CommError("rigctld fechou a ligacao")
        line = line.strip()
        if line.startswith("RPRT"):
            code = line.split()[-1]
            if code != "0":
                raise CommError("rigctld erro " + code)
            return ""
        return line

    def get_ptt(self):
        return self._cmd("t") == "1"

    # --- TX pela barra de espaco ---
    MODES = {"FM": ("FM", "0"), "AM": ("AM", "0"), "CW": ("CW", "0")}

    def get_mode(self):
        mode = self._cmd("m")
        try:
            width = self.file.readline().strip()  # 'm' devolve modo e largura
        except Exception as e:
            raise CommError(str(e))
        return (mode, width or "0")

    def set_mode(self, mode):
        self._cmd("M %s %s" % mode)

    def get_power_raw(self):
        return float(self._cmd("l RFPOWER"))

    def set_power_raw(self, raw):
        self._cmd("L RFPOWER %.3f" % max(0.0, min(1.0, float(raw))))

    def watts_to_raw(self, w, pmax):
        return w / max(1.0, pmax)

    def set_tx(self, on):
        self._cmd("T 1" if on else "T 0")

    def is_ssb(self):
        return self.get_mode()[0] in ("USB", "LSB")  # dados: PKTUSB, PKTLSB

    def get_alc(self):
        """Valor do Hamlib tal como vem (a escala depende do radio)."""
        try:
            return float(self._cmd("l ALC"))
        except ValueError:
            return None

    def get_swr(self):
        try:
            v = float(self._cmd("l SWR"))
        except ValueError:
            return None
        self.last_raw = v
        return v

    def swr_is_max(self, swr):
        return swr >= 9.9


BACKENDS = {
    "kenwood": KenwoodRig,
    "yaesu": YaesuRig,
    "icom": IcomRig,
    "hamlib": HamlibRig,
}


def make_rig(cfg):
    name = cfg["radio"]["backend"].strip().lower()
    if name not in BACKENDS:
        raise ValueError("backend desconhecido: %s (use %s)" % (name, ", ".join(BACKENDS)))
    return BACKENDS[name](cfg)


def shutdown_rig(rig):
    if isinstance(rig, HamlibRig):
        rig.shutdown()
    else:
        rig.close()


# --------------------------------------------------------------------------
# Teclado (consola Windows)
# --------------------------------------------------------------------------

KEYQ = queue.Queue()          # teclas vindas da janela (modo janela)
PTT_HELD = threading.Event()  # barra de espaco premida
STOP = threading.Event()      # janela fechada: terminar
GUI_MODE = False
STATUS = {"modo": "A iniciar", "radio": "", "porta": "", "baud": "",
          "ligado": False, "tx": False, "swr": None, "voz": "", "bruto": None}


def space_still_down():
    """Consola Windows: a barra de espaco continua premida?"""
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x20) & 0x8000)
    except Exception:
        return False


class TxControl:
    """Poe o radio em TX com portadora (FM, potencia baixa) e repoe tudo no fim."""

    def __init__(self, rig, cfg):
        t = cfg["tx"]
        self.rig = rig
        self.enabled = as_bool(t["espaco_tx"])
        self.mode_name = t["modo"].strip().upper()
        self.change_mode = as_bool(t["alterar_modo"])
        self.power_w = float(t["potencia_w"])
        self.change_power = as_bool(t["alterar_potencia"])
        self.pmax = float(t["potencia_max_w"])
        self.max_s = float(t["tempo_max_s"])
        self.active = False
        self.started = 0.0
        self.saved_mode = None
        self.saved_power = None

    def supported(self):
        return all(hasattr(self.rig, a) for a in ("set_tx", "get_mode", "set_mode"))

    def start(self):
        rig = self.rig
        self.saved_mode = self.saved_power = None
        if self.change_power:
            self.saved_power = rig.get_power_raw()
            rig.set_power_raw(rig.watts_to_raw(self.power_w, self.pmax))
            time.sleep(0.05)
        if self.change_mode:
            target = rig.MODES.get(self.mode_name, rig.MODES["FM"])
            self.saved_mode = rig.get_mode()
            if self.saved_mode != target:
                rig.set_mode(target)
                time.sleep(0.1)
        rig.set_tx(True)
        self.active = True
        self.started = time.time()
        log.info("TX pela barra de espaco (modo antes=%s, potencia antes=%s)",
                 self.saved_mode, self.saved_power)

    def stop(self):
        """Volta a RX e repoe modo e potencia. Devolve False se algo falhou."""
        ok = True
        rig = self.rig
        try:
            rig.set_tx(False)
        except Exception as e:
            log.error("Falha ao voltar a RX: %s", e)
            ok = False
        self.active = False
        time.sleep(0.25)
        try:
            if self.saved_mode is not None:
                rig.set_mode(self.saved_mode)
                time.sleep(0.05)
            if self.saved_power is not None:
                rig.set_power_raw(self.saved_power)
        except Exception as e:
            log.error("Falha ao repor modo/potencia: %s", e)
            ok = False
        self.saved_mode = self.saved_power = None
        log.info("Fim do TX pela barra de espaco")
        return ok

    def expired(self):
        return self.active and time.time() - self.started > self.max_s


def read_key():
    if STOP.is_set():
        return "\x1b"
    if GUI_MODE:
        try:
            return KEYQ.get_nowait()
        except queue.Empty:
            return None
    if not IS_WINDOWS:
        # fora do Windows (so para testes): le do stdin sem bloquear
        import select
        try:
            if select.select([sys.stdin], [], [], 0)[0]:
                ch = sys.stdin.read(1)
                if ch == "":
                    return None
                return "\r" if ch == "\n" else ch
        except Exception:
            pass
        return None
    import msvcrt
    if not msvcrt.kbhit():
        return None
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):  # teclas especiais
        msvcrt.getwch()
        return None
    return ch


# --------------------------------------------------------------------------
# Modo de teste (para quem instala / calibra)
# --------------------------------------------------------------------------

def audio_check(speaker, tone):
    """Mostra o estado do audio e faz um teste de voz e tom."""
    if speaker.voice is None:
        print("AVISO: SEM VOZ - %s" % (speaker.error or "desconhecido"), flush=True)
    else:
        print("Voz: %s" % speaker.voice_name, flush=True)
        if speaker.voice_name and "portug" not in speaker.voice_name.lower():
            print("AVISO: a voz não é portuguesa. Instale uma voz pt-PT no Windows "
                  "ou indique nome_voz no config.ini.", flush=True)
    speaker.say("Teste de voz.", force=True)
    speaker.wait()
    if tone.enabled:
        print("Tom: grave (SWR 1) e agudo (SWR %.1f)" % tone.swr_max, flush=True)
        for _ in range(2):
            tone.beep(1.0)
        for _ in range(2):
            tone.beep(tone.swr_max)
    else:
        print("Tom: desligado no config.ini", flush=True)


def list_voices():
    """Diagnostico: lista todas as vozes (SAPI e OneCore) e testa cada uma."""
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    sp = win32com.client.Dispatch("SAPI.SpVoice")
    cats = [("SAPI", r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices"),
            ("OneCore", Speaker.ONECORE)]
    for name, path in cats:
        print("== %s (%s)" % (name, path))
        try:
            cat = win32com.client.Dispatch("SAPI.SpObjectTokenCategory")
            cat.SetId(path, False)
            toks = cat.EnumerateTokens()
        except Exception as e:
            print("   ERRO a listar: %s" % e)
            continue
        print("   %d vozes" % toks.Count)
        for i in range(toks.Count):
            t = toks.Item(i)
            try:
                lang = t.GetAttribute("Language")
            except Exception:
                lang = "?"
            try:
                sp.Voice = t
                sp.Speak("Olá, teste de voz.", 0)
                ok = "OK"
            except Exception as e:
                ok = "FALHOU: %s" % e
            print("   - %s | lingua=%s | %s" % (t.GetDescription(), lang, ok), flush=True)
    return 0


def run_test(cfg):
    rig = make_rig(cfg)
    speaker = Speaker(cfg, enabled=True)
    speaker.echo = False
    tone = Tone(cfg)
    print("SWR Falado %s - modo de teste. Backend: %s" % (VERSION, cfg["radio"]["backend"]))
    audio_check(speaker, tone)
    print("A ligar a %s ..." % cfg["radio"]["porta"])
    try:
        rig.open()
    except CommError as e:
        print("ERRO: sem ligacao ao radio: %s" % e)
        print("Verifique porta, baud, stopbits, rts/dtr e o backend.")
        return 1
    print("Ligado. Ponha o radio em TX com portadora (pouca potencia). Ctrl+C para sair.\n")
    last_announce = 0.0
    try:
        while True:
            try:
                ptt = rig.get_ptt()
                line = "PTT=%s" % ("TX" if ptt else "RX")
                if ptt:
                    swr = rig.get_swr()
                    if swr is None:
                        line += "  medidor: sem leitura"
                    else:
                        line += "  bruto=%s  SWR=%.2f" % (rig.last_raw, swr)
                        if time.time() - last_announce >= 2.5:
                            last_announce = time.time()
                            speaker.say("S W R " + fmt_swr(swr))
                        elif not speaker.speaking():
                            tone.beep(swr)
                else:
                    last_announce = 0.0
                print(line, flush=True)
            except CommError as e:
                print("ERRO: %s" % e, flush=True)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        shutdown_rig(rig)
    return 0


# --------------------------------------------------------------------------
# Configuracao guiada por voz (acessivel, sem editar o config.ini)
# --------------------------------------------------------------------------

KENWOOD_IDS = {"019": "TS-2000", "020": "TS-480", "021": "TS-590S", "023": "TS-590SG"}
YAESU_IDS = {"0681": "FTDX101D", "0682": "FTDX101MP"}
ICOM_ADDRS = {0x94: "IC-7300", 0x98: "IC-7610", 0xA2: "IC-9700", 0xA4: "IC-705", 0x88: "IC-7100"}

ASCII_BAUDS = [9600, 38400, 115200, 4800, 19200, 57600]
ICOM_BAUDS = [115200, 19200, 9600, 4800]
MANUAL_BAUDS = {
    "kenwood": [9600, 115200, 57600, 38400, 19200, 4800],
    "yaesu": [38400, 9600, 19200, 4800],
    "icom": [115200, 19200, 9600, 4800],
    "hamlib": [9600, 38400, 115200, 19200, 4800],
}


def set_ini_values(path, values):
    """Altera chaves no config.ini mantendo os comentarios. values={sec:{k:v}}."""
    lines = []
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    pending = {s.lower(): dict(kv) for s, kv in values.items()}
    out, section = [], None

    def flush_section(sec):
        for k, v in pending.get(sec, {}).items():
            out.append("%s = %s" % (k, v))
        pending.pop(sec, None)

    for line in lines:
        s = line.strip()
        if section is None and s and not s.startswith((";", "#", "[")):
            continue  # linha invalida antes da 1.a seccao (ficheiro estragado)
        if s.startswith("[") and s.endswith("]"):
            if section is not None:
                flush_section(section)
            section = s[1:-1].strip().lower()
            out.append(line)
            continue
        if section in pending and "=" in s and not s.startswith((";", "#")):
            key = s.split("=", 1)[0].strip().lower()
            if key in pending[section]:
                out.append("%s = %s" % (key, pending[section].pop(key)))
                continue
        out.append(line)
    if section is not None:
        flush_section(section)
    for sec in list(pending):
        out.append("")
        out.append("[%s]" % sec)
        flush_section(sec)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


def list_ports():
    try:
        from serial.tools import list_ports as lp
        ports = sorted(lp.comports(), key=lambda p: p.device)
        return [(p.device, p.description or "") for p in ports]
    except Exception:
        return []


def _open_probe(port, baud, rts, stopbits=1):
    import serial
    s = serial.Serial()
    s.port, s.baudrate, s.timeout = port, baud, 0.05
    s.stopbits = serial.STOPBITS_TWO if stopbits == 2 else serial.STOPBITS_ONE
    s.rts, s.dtr = rts, False
    s.open()
    time.sleep(0.15)  # alguns drivers USB (CP210x) precisam de um momento apos abrir
    s.reset_input_buffer()
    return s


def _read_for(s, seconds):
    data, end = b"", time.time() + seconds
    while time.time() < end:
        data += s.read(64)
    return data


def probe_ascii(port, baud, rts):
    """Devolve ('kenwood'|'yaesu', nome) se um radio responder a ID;"""
    s = _open_probe(port, baud, rts, stopbits=2)
    try:
        for attempt in range(2):
            s.write(b";")          # limpa comando a meio no radio
            time.sleep(0.05)
            s.write(b"ID;")
            data = _read_for(s, 0.5)
            log.info("Sonda CAT %s %d rts=%s: %r", port, baud, rts, data[:40])
            for tok in data.decode("ascii", "replace").split(";"):
                tok = tok.strip()
                if tok.startswith("ID") and tok[2:].isdigit():
                    rid = tok[2:]
                    if len(rid) == 4:
                        return "yaesu", "Yaesu " + YAESU_IDS.get(rid, "")
                    return "kenwood", "Kenwood " + KENWOOD_IDS.get(rid, "")
            if not data:
                break  # silencio total: nao vale a pena repetir
        return None
    finally:
        s.close()


def probe_icom(port, baud):
    """Devolve o endereco CI-V se um Icom responder (pedido ao endereco 00)."""
    s = _open_probe(port, baud, False)
    try:
        s.write(bytes([0xFE, 0xFE, 0x00, 0xE0, 0x19, 0x00, 0xFD]))
        data = _read_for(s, 0.4)
        log.info("Sonda CI-V %s %d: %r", port, baud, data[:40])
        for fr in data.split(b"\xfd"):
            fr = fr.lstrip(b"\xfe")
            if len(fr) >= 3 and fr[0] == 0xE0 and fr[2] == 0x19:
                return fr[1]
        return None
    finally:
        s.close()


def try_current_config(ports):
    """1.o passo da procura: a configuracao que ja esta no config.ini."""
    cfg = load_config()
    r = cfg["radio"]
    backend = r["backend"].strip().lower()
    port = r["porta"].strip()
    if backend == "hamlib" or port.upper() not in [d.upper() for d, _ in ports]:
        return None
    rig = make_rig(cfg)
    try:
        rig.open()
    except CommError as e:
        log.info("Configuracao atual nao responde: %s", e)
        return None
    finally:
        shutdown_rig(rig)
    log.info("Configuracao atual responde: %s %s %s", backend, port, r["baud"])
    values = {"backend": backend, "porta": port, "baud": int(r["baud"]),
              "stopbits": int(r["stopbits"]), "rts": "sim" if as_bool(r["rts"]) else "nao",
              "nome": BACKEND_NAMES.get(backend, backend)}
    if backend == "icom":
        values["addr"] = int(cfg["icom"]["endereco_civ"].strip().replace("0x", ""), 16)
    return values


def autodetect(speaker, ports):
    """Procura o radio em todas as portas. Devolve dict de valores ou None."""
    log.info("Procura automatica nas portas: %s", ports)
    found = try_current_config(ports)
    if found:
        return found
    for dev, _desc in ports:
        speaker.say("A procurar na %s." % port_name_spoken(dev), force=True)
        try:
            # 1) sem RTS (seguro para Icom e Kenwood) ; 2) com RTS (Yaesu CAT RTS)
            for baud in ICOM_BAUDS:
                addr = probe_icom(dev, baud)
                if addr is not None:
                    return {"backend": "icom", "porta": dev, "baud": baud, "stopbits": 1,
                            "rts": "nao", "addr": addr,
                            "nome": ICOM_ADDRS.get(addr, "Icom")}
            for rts in (False, True):
                for baud in ASCII_BAUDS:
                    r = probe_ascii(dev, baud, rts)
                    if r:
                        backend, nome = r
                        return {"backend": backend, "porta": dev, "baud": baud,
                                "stopbits": 2 if backend == "yaesu" else 1,
                                "rts": "sim" if rts else "nao", "nome": nome.strip()}
        except Exception as e:
            log.info("Porta %s indisponivel: %s", dev, e)
            speaker.say("%s ocupada ou indisponível." % port_name_spoken(dev), force=True)
            speaker.wait(3000)
    return None


def ask_key(speaker, prompt, valid, repeat_s=25):
    """Fala o prompt e espera por uma tecla valida. Escape devolve None."""
    speaker.say(prompt, force=True)
    last = time.time()
    while True:
        k = read_key()
        if k:
            k = k.lower()
            if k == "\x1b":
                return None
            if k in valid:
                return k
            speaker.say(prompt, force=True)
            last = time.time()
        elif time.time() - last > repeat_s:
            speaker.say(prompt, force=True)
            last = time.time()
        time.sleep(0.05)


def ask_number(speaker, prompt):
    """Le digitos ate Enter (cada digito e repetido em voz)."""
    speaker.say(prompt, force=True)
    digits = ""
    while True:
        k = read_key()
        if k:
            if k == "\x1b":
                return None
            if k == "\r":
                if digits:
                    return digits
                speaker.say(prompt, force=True)
            elif k == "\b":
                digits = digits[:-1]
                speaker.say("Apagado.", force=True)
            elif k.isdigit():
                digits += k
                speaker.say(k, force=True)
        time.sleep(0.05)


def choose_from(speaker, title, items):
    """items: lista de (valor, texto). Ate 9 opcoes, escolha por numero."""
    items = items[:9]
    text = title + " " + ". ".join("%d, %s" % (i + 1, t) for i, (_, t) in enumerate(items)) + "."
    k = ask_key(speaker, text, [str(i + 1) for i in range(len(items))])
    return None if k is None else items[int(k) - 1][0]


def save_radio(values):
    radio = {
        "backend": values["backend"],
        "porta": values["porta"],
        "baud": values["baud"],
        "stopbits": values.get("stopbits", 1),
        "rts": values.get("rts", "nao"),
        "dtr": "nao",
        "configurado": "sim",
    }
    data = {"radio": radio}
    if values.get("addr") is not None:
        data["icom"] = {"endereco_civ": "%02X" % values["addr"]}
    if values.get("modelo"):
        data["hamlib"] = {"modelo": values["modelo"]}
    set_ini_values(CONFIG_PATH, data)
    log.info("Configuracao guardada: %s", data)


def test_connection(speaker):
    cfg = load_config()
    speaker.say("A testar a ligação.", force=True)
    speaker.wait()
    rig = make_rig(cfg)
    try:
        rig.open()
        speaker.say("Ligação ao rádio funciona.", force=True)
        return True
    except CommError as e:
        log.warning("Teste de ligacao falhou: %s", e)
        speaker.say("O rádio não respondeu. Verifique a configuração.", force=True)
        return False
    finally:
        shutdown_rig(rig)
        speaker.wait()


def wizard_manual(speaker, ports):
    backend = choose_from(speaker, "Escolha o tipo de rádio.",
                          [("kenwood", "Kenwood"), ("yaesu", "Yaesu"),
                           ("icom", "Icom"), ("hamlib", "outro rádio, com Hamlib")])
    if backend is None:
        return None
    if not ports:
        speaker.say("Não encontrei portas COM. Ligue o cabo do rádio.", force=True)
        speaker.wait()
        return None
    port = choose_from(speaker, "Escolha a porta.",
                       [(d, port_name_spoken(d)) for d, _ in ports])
    if port is None:
        return None
    baud = choose_from(speaker, "Escolha a velocidade, igual à do menu do rádio.",
                       [(b, str(b)) for b in MANUAL_BAUDS[backend]])
    if baud is None:
        return None
    values = {"backend": backend, "porta": port, "baud": baud,
              "stopbits": 2 if backend == "yaesu" else 1,
              "rts": "nao" if backend == "icom" else "sim"}
    if backend == "icom":
        try:
            addr = probe_icom(port, baud)
        except Exception:
            addr = None
        if addr is not None:
            values["addr"] = addr
    if backend == "hamlib":
        modelo = ask_number(speaker, "Escreva o número do modelo Hamlib e prima Enter.")
        if modelo is None:
            return None
        values["modelo"] = modelo
    return values


def wizard_voice_speed(speaker):
    if speaker.voice is None:
        speaker.say("Voz indisponível.", force=True)
        return
    rate = int(speaker.voice.Rate)
    prompt = "Velocidade da voz %d. Mais para acelerar, menos para abrandar, Enter para guardar."
    speaker.say(prompt % rate, force=True)
    while True:
        k = read_key()
        if k in ("+", "="):
            rate = min(10, rate + 1)
        elif k in ("-", "_"):
            rate = max(-10, rate - 1)
        elif k == "\r":
            set_ini_values(CONFIG_PATH, {"audio": {"velocidade_voz": rate}})
            speaker.say("Guardado.", force=True)
            speaker.wait()
            return
        elif k == "\x1b":
            return
        else:
            time.sleep(0.05)
            continue
        speaker.voice.Rate = rate
        speaker.say("Velocidade %d." % rate, force=True)


def run_wizard(cfg, speaker=None):
    """Configuracao por voz. Devolve True se guardou alguma alteracao."""
    STATUS.update(modo="Configuração", ligado=False, tx=False)
    speaker = speaker or Speaker(cfg, enabled=True)
    speaker.say("Configuração do medidor de SWR. Ligue o rádio e o cabo antes de continuar.",
                force=True)
    speaker.wait()
    changed = False
    while True:
        k = ask_key(speaker,
                    "Menu de configuração. 1, procurar o rádio automaticamente. "
                    "2, configurar manualmente. 3, velocidade da voz. 4, testar a ligação. "
                    "Escape para sair.",
                    ["1", "2", "3", "4"])
        if k is None:
            speaker.say("Fim da configuração.", force=True)
            speaker.wait()
            return changed
        ports = list_ports()
        if k == "1":
            if not ports:
                speaker.say("Não encontrei portas COM. Ligue o cabo do rádio.", force=True)
                speaker.wait()
                continue
            found = autodetect(speaker, ports)
            speaker.wait()
            if not found:
                speaker.say("Não encontrei nenhum rádio. Confirme que está ligado e que "
                            "nenhum outro programa usa a porta. Pode tentar a configuração manual.",
                            force=True)
                speaker.wait()
                continue
            desc = "Encontrei %s na %s, a %d." % (found["nome"], port_name_spoken(found["porta"]),
                                                   found["baud"])
            k2 = ask_key(speaker, desc + " Enter para guardar, Escape para cancelar.", ["\r"])
            if k2 is None:
                continue
            save_radio(found)
            changed = True
            speaker.say("Guardado.", force=True)
            speaker.wait()
        elif k == "2":
            values = wizard_manual(speaker, ports)
            if values:
                save_radio(values)
                changed = True
                speaker.say("Guardado.", force=True)
                speaker.wait()
                test_connection(speaker)
        elif k == "3":
            wizard_voice_speed(speaker)
            changed = True
        elif k == "4":
            test_connection(speaker)


# --------------------------------------------------------------------------
# Programa principal
# --------------------------------------------------------------------------

def fmt_swr(swr):
    return ("%.1f" % swr).replace(".", ",")


HELP = ("Ajuda. Mantenha a barra de espaço premida para transmitir e medir o SWR. "
        "Enter repete o último valor. A diz o A L C. T liga ou desliga o tom. "
        "V liga ou desliga a voz. C abre a configuração. Escape sai do programa.")


def set_title():
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("SWR Falado")
        except Exception:
            pass


def run_program(args):
    """Logica principal (corre na consola ou numa thread por tras da janela)."""
    cfg = load_config()
    if "--configurar" in args or not os.path.exists(CONFIG_PATH) \
            or not as_bool(cfg["radio"]["configurado"]):
        run_wizard(cfg)
        cfg = load_config()
    while not STOP.is_set():
        result = run_session(cfg)
        if result != "config" or STOP.is_set():
            return 0
        run_wizard(cfg)
        cfg = load_config()
    return 0


BACKEND_NAMES = {"kenwood": "Kenwood", "yaesu": "Yaesu", "icom": "Icom", "hamlib": "Hamlib"}


def run_gui(args):
    """Janela simples: configuracao do radio + indicador verde/vermelho."""
    global GUI_MODE
    import tkinter as tk

    GUI_MODE = True
    result = {}

    def worker():
        try:
            result["rc"] = run_program(args)
        except Exception:
            log.exception("Erro fatal")
            result["rc"] = 1

    root = tk.Tk()
    root.title("SWR Falado - by %s" % AUTHOR)
    root.resizable(False, False)
    BG, FG = "#1e1e1e", "#f0f0f0"
    root.configure(bg=BG, padx=18, pady=14)
    big = ("Segoe UI", 22, "bold")
    mid = ("Segoe UI", 13, "bold")
    small = ("Segoe UI", 11)

    top = tk.Frame(root, bg=BG)
    top.pack(fill="x")
    led = tk.Canvas(top, width=34, height=34, bg=BG, highlightthickness=0)
    dot = led.create_oval(3, 3, 31, 31, fill="#c62828", outline="")
    led.pack(side="left")
    lbl_state = tk.Label(top, text="Sem ligação", font=mid, bg=BG, fg=FG)
    lbl_state.pack(side="left", padx=10)

    grid = tk.Frame(root, bg=BG)
    grid.pack(fill="x", pady=(12, 6))
    fields = {}
    for row, (key, name) in enumerate([("radio", "Rádio"), ("porta", "Porta"),
                                       ("baud", "Velocidade"), ("modo", "Estado"),
                                       ("voz", "Voz"), ("bruto", "Medidor (bruto)")]):
        tk.Label(grid, text=name + ":", font=small, bg=BG, fg="#9e9e9e",
                 anchor="w").grid(row=row, column=0, sticky="w", padx=(0, 10))
        v = tk.Label(grid, text="", font=small, bg=BG, fg=FG, anchor="w")
        v.grid(row=row, column=1, sticky="w")
        fields[key] = v

    lbl_swr = tk.Label(root, text="SWR  —", font=big, bg=BG, fg=FG)
    lbl_swr.pack(pady=(6, 10))

    btns = tk.Frame(root, bg=BG)
    btns.pack(fill="x")
    tk.Button(btns, text="Configurar (C)", font=small, takefocus=0,
              command=lambda: KEYQ.put("c")).pack(side="left", expand=True, fill="x", padx=(0, 6))
    tk.Button(btns, text="Sair (Esc)", font=small, takefocus=0,
              command=lambda: close()).pack(side="left", expand=True, fill="x")
    tk.Label(root, text="Espaço (premido) TX · Enter repete · A ALC · T tom · V voz · H ajuda",
             font=("Segoe UI", 9), bg=BG, fg="#9e9e9e").pack(pady=(10, 0))
    tk.Label(root, text="SWR Falado %s · by %s" % (VERSION, AUTHOR), font=("Segoe UI", 9),
             bg=BG, fg="#757575").pack(pady=(4, 0))

    special = {"Escape": "\x1b", "Return": "\r", "KP_Enter": "\r",
               "BackSpace": "\b", "plus": "+", "minus": "-", "KP_Add": "+",
               "KP_Subtract": "-"}

    last_space = [0.0]

    def space_down(ev):
        last_space[0] = time.time()
        PTT_HELD.set()
        return "break"

    def space_up(ev):
        # a repeticao automatica do teclado pode gerar "largar" falsos:
        # so larga se nao vier outro "premir" logo a seguir
        t = time.time()

        def check():
            if last_space[0] <= t:
                PTT_HELD.clear()
        root.after(90, check)
        return "break"

    def focus_out(ev):
        PTT_HELD.clear()  # seguranca: janela perdeu o foco -> RX

    def on_key(ev):
        if ev.keysym == "space":
            return
        ch = special.get(ev.keysym) or (ev.char if ev.char and ev.char.isprintable() else None)
        if ev.keysym.startswith("KP_") and ev.keysym[3:].isdigit():
            ch = ev.keysym[3:]
        if ch:
            KEYQ.put(ch)

    def close():
        STOP.set()

    root.bind_all("<Key>", on_key)
    root.bind_all("<KeyPress-space>", space_down)
    root.bind_all("<KeyRelease-space>", space_up)
    root.bind("<FocusOut>", focus_out)
    root.protocol("WM_DELETE_WINDOW", close)

    th = threading.Thread(target=worker, daemon=True)
    th.start()

    def refresh():
        st = dict(STATUS)
        if st["modo"] == "Configuração":
            color, state = "#f9a825", "A configurar"
        elif st["ligado"]:
            color, state = "#2e7d32", ("Ligado — EM TX" if st["tx"] else "Ligado")
        else:
            color, state = "#c62828", "Sem ligação"
        led.itemconfig(dot, fill=color)
        lbl_state.config(text=state)
        for k, w in fields.items():
            v = st.get(k)
            w.config(text="—" if v is None or v == "" else str(v))
        swr = st["swr"]
        lbl_swr.config(text="SWR  " + (fmt_swr(swr) if swr is not None else "—"),
                       fg=("#ef5350" if swr is not None and swr >= 2.0 else FG))
        title = "SWR Falado - " + state
        if swr is not None:
            title += " - SWR " + fmt_swr(swr)
        if root.title() != title:
            root.title(title)  # o leitor de ecra le o titulo da janela
        if not th.is_alive():
            root.destroy()
            return
        root.after(250, refresh)

    root.after(250, refresh)
    root.lift()
    root.attributes("-topmost", True)
    root.after(800, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.mainloop()
    STOP.set()
    th.join(timeout=5)
    return result.get("rc", 0)


def main():
    set_title()
    args = sys.argv[1:]
    if "--vozes" in args:
        return list_voices()
    if "--teste" in args:
        return run_test(load_config())
    if "--consola" not in args:
        try:
            import tkinter  # noqa: F401
            return run_gui(args)
        except ImportError:
            log.warning("tkinter indisponivel, a usar a consola")
    return run_program(args)


def run_session(cfg):
    m = cfg["medicao"]
    poll = float(m["intervalo_leitura_s"])
    announce_every = float(m["intervalo_anuncio_s"])
    settle = float(m["espera_estabilizar_s"])
    n_avg = max(1, int(m["media_amostras"]))
    alarm = float(m["alarme_swr"])
    say_start = as_bool(m["anunciar_inicio_tx"])
    say_end = as_bool(m["anunciar_fim_tx"])
    err_every = float(m["repetir_erro_s"])
    prefix = cfg["audio"]["prefixo"].strip()
    measure_ssb = as_bool(m["medir_em_ssb"])

    speaker = Speaker(cfg)
    tone = Tone(cfg)
    rig = make_rig(cfg)
    txc = TxControl(rig, cfg)
    tx_locked = False  # depois do limite de tempo, so volta a TX apos largar o espaco
    skip_end_msg = False  # nao tapar o aviso de limite de tempo com o "Fim."
    r = cfg["radio"]
    backend = r["backend"].strip().lower()
    STATUS.update(modo="A ligar", ligado=False, tx=False, swr=None, bruto=None,
                  radio=BACKEND_NAMES.get(backend, backend) +
                  (" (modelo %s)" % cfg["hamlib"]["modelo"] if backend == "hamlib" else ""),
                  porta=r["porta"].strip(), baud=r["baud"].strip(),
                  voz=speaker.voice_name or "sem voz")
    if speaker.voice is None:
        print("AVISO: SEM VOZ - %s" % (speaker.error or "desconhecido"), flush=True)
        for _ in range(3):  # aviso sonoro: tres bips
            tone.beep(3.0)
    else:
        log.info("Voz em uso: %s", speaker.voice_name)

    def swr_text(swr):
        if rig.swr_is_max(swr):
            return "Atenção, %s muito alto" % prefix
        txt = "%s %s" % (prefix, fmt_swr(swr))
        if swr >= alarm:
            txt = "Atenção, " + txt
        return txt

    def rig_in_ssb():
        if measure_ssb:
            return False
        try:
            return rig.is_ssb()
        except CommError as e:
            log.warning("Nao consegui ler o modo: %s", e)
            return False

    def alc_text(value):
        if isinstance(rig, HamlibRig):
            return "A L C " + ("%.2f" % value).replace(".", ",")
        return "A L C %d por cento" % value

    log.info("SWR Falado %s by %s", VERSION, AUTHOR)
    speaker.say("Medidor de SWR falado, por %s. A ligar ao rádio." % AUTHOR_SPOKEN, force=True)
    speaker.wait()

    def safe_stop():
        if txc.active and not txc.stop():
            speaker.say("Atenção, verifique o rádio: não consegui repor o modo ou a potência.",
                        force=True)

    connected = False
    last_err_spoken = 0.0
    last_try = 0.0
    in_tx = False
    tx_start = 0.0
    samples = []
    last_swr = None
    last_announce = 0.0
    skip_swr = False      # TX em SSB: nao medir SWR
    alc_recent = []       # (instante, valor) dos ultimos segundos de TX
    alc_peak = None       # maximo da ultima transmissao
    alc_errors = 0        # ao fim de 3 falhas seguidas deixa de ler o ALC

    try:
        while True:
            t0 = time.time()

            if STOP.is_set():
                break

            # ---- teclado ----
            key = read_key()
            if key:
                k = key.lower()
                if k in ("\x1b", "q"):
                    safe_stop()
                    speaker.say("A terminar.", force=True)
                    speaker.wait(3000)
                    break
                elif k == " " and txc.enabled:
                    PTT_HELD.set()  # consola: barra de espaco premida
                elif k == "\r" or k == " ":
                    if last_swr is not None:
                        speaker.say(swr_text(last_swr), force=True)
                    else:
                        speaker.say("Ainda sem medição.", force=True)
                elif k == "a":
                    value = max((v for _, v in alc_recent), default=None) if in_tx else alc_peak
                    if value is not None:
                        speaker.say(alc_text(value), force=True)
                    elif alc_errors >= 3:
                        speaker.say("Este rádio não dá leitura de A L C.", force=True)
                    else:
                        speaker.say("Ainda sem leitura de A L C.", force=True)
                elif k == "t":
                    tone.enabled = not tone.enabled
                    speaker.say("Tom ligado." if tone.enabled else "Tom desligado.", force=True)
                elif k == "v":
                    speaker.enabled = not speaker.enabled
                    speaker.say("Voz ligada." if speaker.enabled else "Voz desligada.", force=True)
                elif k == "h":
                    speaker.say(HELP, force=True)
                elif k == "c":
                    safe_stop()
                    shutdown_rig(rig)
                    return "config"

            # ---- ligacao ----
            if not connected:
                if t0 - last_try >= 3.0:
                    last_try = t0
                    try:
                        rig.open()
                        connected = True
                        STATUS.update(ligado=True, modo="Em receção")
                        rid = getattr(rig, "radio_id", None)
                        STATUS["radio"] = getattr(rig, "name", STATUS["radio"]) + \
                            (" (ID%s)" % rid if rid else "")
                        log.info("Ligado: %s", rig.describe())
                        speaker.say("Pronto. %s. Coloque o rádio em transmissão com portadora."
                                    % rig.describe(), force=True)
                    except CommError as e:
                        STATUS.update(modo="Sem ligação")
                        log.warning("Sem ligacao: %s", e)
                        if t0 - last_err_spoken >= err_every:
                            last_err_spoken = t0
                            speaker.say("Sem ligação ao rádio. Verifique se está ligado e o cabo.",
                                        force=True)
                time.sleep(0.1)
                continue

            # ---- TX pela barra de espaco ----
            try:
                if not GUI_MODE and PTT_HELD.is_set() and not space_still_down():
                    PTT_HELD.clear()
                held = PTT_HELD.is_set() and txc.enabled
                if not held:
                    tx_locked = False
                if held and not txc.active and not tx_locked:
                    if txc.supported():
                        txc.start()
                    else:
                        tx_locked = True
                        speaker.say("Este rádio não permite transmitir pelo programa.", force=True)
                elif txc.active and not held:
                    safe_stop()
                elif txc.expired():
                    safe_stop()
                    tx_locked = True
                    skip_end_msg = True
                    msg = "Limite de tempo. Fim da transmissão."
                    if last_swr is not None:
                        msg += " Último " + swr_text(last_swr)
                    speaker.say(msg, force=True)
            except CommError:
                txc.active = False
                log.exception("Erro no TX pela barra de espaco")
                try:
                    rig.set_tx(False)
                except Exception:
                    pass

            # ---- medicao ----
            try:
                ptt = rig.get_ptt()
                STATUS.update(tx=ptt, modo="Em transmissão" if ptt else "Em receção")

                if ptt and not in_tx:
                    in_tx = True
                    tx_start = t0
                    samples = []
                    last_announce = 0.0
                    alc_recent = []
                    alc_peak = None
                    skip_swr = rig_in_ssb()
                    if say_start and not skip_swr:
                        speaker.say("A medir.")

                if ptt and skip_swr:
                    STATUS["modo"] = "Em transmissão (SSB, sem SWR)"

                if ptt and alc_errors < 3:
                    try:
                        alc = rig.get_alc()
                        alc_errors = 0
                    except CommError as e:
                        alc = None
                        alc_errors += 1
                        log.warning("Sem leitura de ALC: %s", e)
                    if alc is not None:
                        now = time.time()
                        alc_recent = [(ts, v) for ts, v in alc_recent if now - ts <= 3.0]
                        alc_recent.append((now, alc))
                        alc_peak = alc if alc_peak is None else max(alc_peak, alc)

                if ptt and not skip_swr and t0 - tx_start >= settle:
                    swr = rig.get_swr()
                    if swr is not None:
                        samples.append(swr)
                        samples = samples[-n_avg:]
                        last_swr = sorted(samples)[len(samples) // 2]  # mediana
                        STATUS["swr"] = last_swr
                        STATUS["bruto"] = rig.last_raw
                        log.info("Leitura: bruto=%s SWR=%.2f", rig.last_raw, swr)
                        if time.time() - last_announce >= announce_every:
                            last_announce = time.time()
                            speaker.say(swr_text(last_swr))
                        elif tone.during_voice or not speaker.speaking():
                            tone.beep(last_swr)

                if not ptt and in_tx:
                    in_tx = False
                    if skip_end_msg:
                        skip_end_msg = False
                    elif say_end and not skip_swr:
                        if last_swr is not None and samples:
                            speaker.say("Fim. " + swr_text(last_swr))
                        else:
                            speaker.say("Fim. Sem leitura de SWR.")

            except CommError as e:
                log.warning("Erro de comunicacao: %s", e)
                txc.active = False
                rig.close()
                connected = False
                in_tx = False
                STATUS.update(ligado=False, tx=False, modo="Sem ligação")
                last_err_spoken = time.time()
                speaker.say("Perdi a ligação ao rádio. A tentar de novo.", force=True)

            dt = time.time() - t0
            if dt < poll:
                time.sleep(poll - dt)

    except KeyboardInterrupt:
        pass
    finally:
        try:
            safe_stop()
        except Exception:
            log.exception("Erro ao terminar o TX")
        shutdown_rig(rig)
    return "sair"


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        log.exception("Erro fatal")
        try:
            Speaker(load_config()).say("Erro no programa. Consulte o ficheiro de registo.", force=True)
            time.sleep(4)
        except Exception:
            pass
        raise
