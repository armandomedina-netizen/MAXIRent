import sys
from pathlib import Path

# Agrega la carpeta del dashboard al path para importar mtto_dash y construir desde las pruebas.
sys.path.insert(0, str(Path(__file__).resolve().parent))
