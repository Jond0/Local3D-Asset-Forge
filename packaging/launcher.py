"""Point d'entrée PyInstaller."""
# `ssl` DOIT être importé avant PySide6 : Qt WebEngine embarque sa propre libcrypto-3 ; si elle est chargée
# d'abord, Windows la réutilise pour _ssl.pyd → « DLL load failed while importing _ssl » (constaté au build).
import ssl  # noqa: F401

from app.main import main

if __name__ == "__main__":
    raise SystemExit(main())
