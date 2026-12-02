"""Automação para download e conversão dos dados diários MERGE/CPTEC.

O pacote baixa os arquivos GRIB2 do produto MERGE (CPTEC/INPE), recorta
(opcionalmente) por caixa lon/lat ou polígono e converte para NetCDF.
"""

__version__ = "1.0.0"
__author__ = "Felipe Alexandre"
__license__ = "MIT"

__all__ = ["__version__"]
