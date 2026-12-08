# -*- coding: utf-8 -*-
"""Monta dist\\SWR_Falado e dist\\SWR_Falado.zip a partir do .exe gerado."""
import os
import re
import shutil
import sys

here = os.path.dirname(os.path.abspath(__file__))
dist = os.path.join(here, "dist")
out = os.path.join(dist, "SWR_Falado")
exe = os.path.join(dist, "SWR_Falado.exe")

if not os.path.exists(exe):
    sys.exit("Nao encontrei %s - o PyInstaller falhou?" % exe)

if os.path.exists(out):
    shutil.rmtree(out)
os.makedirs(out)

shutil.move(exe, os.path.join(out, "SWR_Falado.exe"))
for name in ("LEIAME.txt", "criar_atalho.bat"):
    shutil.copy2(os.path.join(here, name), out)

# config.ini limpo: "configurado = nao" para abrir a configuracao por voz
with open(os.path.join(here, "config.ini"), encoding="utf-8-sig") as f:
    text = f.read()
text, n = re.subn(r"(?m)^configurado\s*=.*$", "configurado = nao", text)
if n == 0:
    # so a linha que e o cabecalho da seccao (nao o "[radio]" dos comentarios)
    text = re.sub(r"(?m)^\[radio\][ \t]*$", "[radio]\nconfigurado = nao", text, count=1)
with open(os.path.join(out, "config.ini"), "w", encoding="utf-8") as f:
    f.write(text)

zip_base = os.path.join(dist, "SWR_Falado")
shutil.make_archive(zip_base, "zip", root_dir=dist, base_dir="SWR_Falado")
print("Feito:")
print("  " + out)
print("  " + zip_base + ".zip")
