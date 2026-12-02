# Automação Para Download de Chuva MERGE

[![Python](https://img.shields.io/badge/python-3.9%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Baixa a **precipitação diária MERGE/CPTEC/INPE** em GRIB2, recorta por
**caixa lon/lat** ou **polígono** e converte para **NetCDF CF**, com modo
idempotente para **cron**. O GRIB2 original é removido após a conversão.

![Mapa diário do MERGE](docs/img/merge_daily_20261201.png)

*Exemplo de precipitação acumulada em 24 h do MERGE, válida para 01/12/2026
12Z. Fonte: INPE/CPTEC — <https://data.inpe.br/dados/merge/>.*

---

## Por que usar

| Recurso | Como funciona |
|---|---|
| **Dia anterior automático** | Sem argumentos, processa `hoje - 1` na máquina de execução. |
| **Data única ou intervalo** | `--date 2026-12-01` ou `--start 2026-11-01 --end 2026-11-30` (inclusive, atravessa anos). |
| **Recorte por caixa** | `--lonlatbox OESTE LESTE SUL NORTE`: mantém células com centro dentro da caixa. |
| **Recorte por polígono** | `--polygon area.geojson` (GeoJSON, Shapefile ou WKT), com `all_touched=True`. |
| **Conversão para NetCDF** | `prec(time, lat, lon)` em mm, compressão interna, atributos CF e proveniência. |
| **Limpeza de disco** | O `.grib2` é apagado após cada conversão bem-sucedida (opcionalmente preservado). |
| **Concatenação** | Intervalos geram um único NetCDF com todos os dias. |
| **Base incremental** | `--append` acrescenta só datas novas, sem duplicar, ideal para cron. |
| **Reconstrução segura** | `--append --overwrite` reconstrói a base em arquivo temporário e só publica no final. |
| **Recorte antes da conversão** | O GRIB é lido já na janela do recorte, economizando memória e disco. |

## Fonte dos dados

Os arquivos são públicos e ficam no servidor do CPTEC/INPE. O script usa
**HTTPS** (o mesmo caminho disponível via FTP):

```text
https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY/AAAA/MM/MERGE_CPTEC_AAAAMMDD.grib2
https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY/AAAA/MM/MERGE_CPTEC_AAAAMMDD.ctl
https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY/AAAA/MM/MERGE_CPTEC_AAAAMMDD.idx
```

Exemplo:

- <https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY/2026/12/MERGE_CPTEC_20261201.grib2>
- <https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY/2026/12/MERGE_CPTEC_20261201.ctl>
- <https://ftp.cptec.inpe.br/modelos/tempo/MERGE/GPM/DAILY/2026/12/MERGE_CPTEC_20261201.idx>

O GRIB2 contém a mensagem `PREC` (precipitação, kg m⁻² ≡ mm) e uma segunda
mensagem auxiliar (`NEST`). O script seleciona a banda de precipitação pelos
metadados GRIB, não pela posição. Os arquivos `.ctl` e `.idx` não são
necessários para a conversão; podem ser baixados com `--metadata`.

Documentação oficial e figuras: <https://data.inpe.br/dados/merge/>.

<p align="center">
  <img src="docs/img/merge_banner.jpg" alt="MERGE - cobertura da América do Sul" width="720">
</p>

## Instalação

### Linux/macOS

```bash
git clone https://github.com/felipefalexandre/auto-merge-cptec-download.git
cd auto-merge-cptec-download

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .

merge-cptec --version
```

### Windows (PowerShell)

```powershell
git clone https://github.com/felipefalexandre/auto-merge-cptec-download.git
cd auto-merge-cptec-download

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .

merge-cptec --version
```

### Conda (recomendado se já usa GDAL)

```bash
conda create -n merge-cptec -c conda-forge python=3.12 \
  rasterio netcdf4 shapely pyshp requests numpy
conda activate merge-cptec
pip install -e .
```

> O `rasterio` precisa do driver **GRIB** do GDAL. As rodas do PyPI já o
> incluem; no conda, o pacote `rasterio` também. Teste com:
> `python -c "import rasterio; print(rasterio.__version__)"`.

## Uso rápido

```bash
# 1) Dia anterior (padrão). Ideal para cron, com base incremental.
merge-cptec --output-dir /dados/merge --append

# 2) Uma data específica (grade completa).
merge-cptec --date 2026-12-01 --output-dir /dados/merge

# 3) Intervalo com recorte por caixa (oeste leste sul norte).
merge-cptec --start 2026-11-01 --end 2026-11-30 \
  --lonlatbox -60 -45 -20 -5 --output-dir /dados/merge

# 4) Intervalo com polígono e base incremental.
merge-cptec --start 2026-11-01 --end 2026-11-30 \
  --polygon examples/polygon.geojson --append \
  --output-dir /dados/merge --suffix minha_area

# 5) Simular sem baixar (mostra datas, URLs e destino).
merge-cptec --start 2026-11-01 --end 2026-11-05 --dry-run
```

Também é possível rodar sem instalar o pacote:

```bash
python merge_cptec.py --date 2026-12-01 --output-dir ./dados/merge
```

### Recortes

**Caixa lon/lat** — mantém as células cujo **centro** cai dentro da caixa:

```bash
merge-cptec --date 2026-12-01 --lonlatbox -74 -34 -34 6
# equivalem: --lonlatbox=-74,-34,-34,6  e  --lonlatbox "-74,-34,-34,6"
```

**Polígono** — usa `all_touched=True`: qualquer célula de 0,1° tocada pelo
polígono é mantida. O NetCDF resultante é retangular (caixa envolvente) e as
células fora do polígono recebem `_FillValue = -9999`.

```bash
merge-cptec --date 2026-12-01 --polygon examples/polygon.geojson
merge-cptec --date 2026-12-01 --polygon examples/polygon.wkt
merge-cptec --date 2026-12-01 --polygon "POLYGON ((-52 -19, -46 -19, -46 -12, -52 -12, -52 -19))"
```

Formatos aceitos: GeoJSON (`.geojson`/`.json`), Shapefile (`.shp`) e WKT.
As coordenadas devem estar em **EPSG:4326**. Vários polígonos no mesmo
arquivo são unidos.

### Base incremental e cron

Com `--append`, o destino padrão é `MERGE_CPTEC_BASE[_recorte].nc`. Datas já
presentes são ignoradas, então o comando pode rodar todos os dias sem medo de
duplicar:

```bash
# Roda todo dia às 06:30, baixando o dia anterior.
30 6 * * * cd /opt/auto-merge-cptec && \
  /usr/bin/flock -n /tmp/merge-cptec.lock \
  .venv/bin/merge-cptec --output-dir /dados/merge --append \
  --lonlatbox -74 -34 -34 6 >> /dados/merge/cron.log 2>&1
```

Arquivos prontos para systemd estão em [`deploy/`](deploy/). O manual completo
traz cron, systemd, Windows Task Scheduler, logrotate e solução de problemas:
**[docs/MANUAL.md](docs/MANUAL.md)**.

## Saída

```text
dados/merge/
├── MERGE_CPTEC_20261201.nc              # dia único, grade completa
├── MERGE_CPTEC_20261101_20261130_bbox.nc # intervalo concatenado
├── MERGE_CPTEC_BASE_bbox.nc             # base incremental (--append)
├── grib/                                # só com --keep-grib
│   └── MERGE_CPTEC_20261201.grib2
└── metadata/                            # só com --metadata
    ├── MERGE_CPTEC_20261201.ctl
    └── MERGE_CPTEC_20261201.idx
```

Estrutura do NetCDF:

```text
dimensions:
    time = UNLIMITED ; // (1 ou N dias)
    lat  = 924 ;
    lon  = 1001 ;
variables:
    double time(time) ;        // days since 1970-01-01 00:00:00, 12:00 UTC
    double lat(lat) ;          // -60.05 ... 32.25 (crescente)
    double lon(lon) ;          // -120.05 ... -20.05 (crescente)
    int    crs ;
    float  prec(time, lat, lon) ;
                               // mm, _FillValue = -9999
```

- `prec`: precipitação acumulada em 24 h (`kg m⁻²` ≡ `mm`), `float32`,
  compressão `zlib` + `shuffle`.
- `time`: instante **12Z** do dia, como no `tdef` do `.ctl` do INPE.
- `lat`/`lon`: centros de célula, em ordem crescente (padrão CF).
- Atributos globais de proveniência: `source_url`, `source_checksum` (SHA-256
  do GRIB), `merge_processing_command`, `clip_type`, `clip_all_touched`,
  `clip_wkt`, `history`, entre outros.

Leitura com Python:

```python
import xarray as xr

ds = xr.open_dataset("dados/merge/MERGE_CPTEC_20261201_bbox.nc")
print(ds.prec.sel(time="2026-12-01", method="nearest"))
```

## Sobre o MERGE

O MERGE combina precipitação observada em superfície com estimativas de
satélite (GPM-IMERG), corrigindo erros sistemáticos (Rozante et al., 2010).
A versão atual usa IMERG V07B e uma rede observacional ampliada em parceria
com o ONS. A grade é regular de 0,1° (1001 × 924 pontos), com arquivos diários
em GRIB2.

<p align="center">
  <img src="docs/img/merge_ets.png" alt="Avaliação do MERGE por ETS" width="680">
</p>

*Figura 2 da referência: ETS do MERGE (preto) e de outros produtos para as
regiões R1–R4. Figura adaptada de Rozante et al. (2018), conforme a página do
INPE. Fonte: <https://data.inpe.br/dados/merge/>.*

### Citação

- Rozante, J. R., Moreira, D. S., de Goncalves, L. G. G., & Vila, D. A.
  (2010). *Combining TRMM and Surface Observations of Precipitation:
  Technique and Validation over South America*. Weather and Forecasting, 25,
  885–894. <https://doi.org/10.1175/2010WAF2222325.1>
- Rozante, J. R., Gutierrez, E. R., Fernandes, A. de A., & Vila, D. A.
  (2020). *Performance of precipitation products obtained from combinations
  of satellite and surface observations*. International Journal of Remote
  Sensing, 41(19), 7585–7604.
  <https://doi.org/10.1080/01431161.2020.1763504>
- Rozante, J. R., & Rozante, G. (2024). *IMERG V07B and V06B: A Comparative
  Study of Precipitation Estimates Across South America with a Detailed
  Evaluation of Brazilian Rainfall Patterns*. Remote Sensing, 16, 4722.
  <https://doi.org/10.3390/rs16244722>
- INPE/CPTEC. *Produto de precipitação MERGE*.
  <https://data.inpe.br/dados/merge/>

## Estrutura do repositório

```text
auto-merge-cptec-download/
├── merge_cptec.py              # atalho: python merge_cptec.py ...
├── mergecptec/
│   ├── cli.py                  # argumentos e ponto de entrada
│   ├── pipeline.py             # orquestração download -> NetCDF
│   ├── download.py             # HTTP com retry e escrita atômica
│   ├── grib.py                 # leitura do GRIB2 (rasterio/GDAL)
│   ├── geo.py                  # caixa/polígono, all_touched, WKT/GeoJSON/SHP
│   ├── store.py                # NetCDF, concatenação e append
│   └── dates.py                # datas, intervalo e eixo CF
├── tests/                      # 33 testes unitários + 1 integração opcional
├── docs/MANUAL.md              # manual completo
├── examples/                   # polígonos de exemplo
└── deploy/                     # cron, systemd, logrotate e CI de exemplo
```

## Desenvolvimento e testes

```bash
pip install -e ".[dev]"
pytest -q -m "not integration"     # testes unitários, sem rede

# Teste real contra o servidor do INPE (baixa 1 dia):
MERGE_RUN_INTEGRATION=1 pytest -q -m integration
```

O repositório inclui um workflow de CI de exemplo em
`deploy/github-workflows-ci.yml.example`. Para ativá-lo, copie para
`.github/workflows/ci.yml` e envie com uma credencial que tenha o escopo
`workflow` do GitHub.

## Limitações e avisos

- Este projeto **não é oficial** do INPE/CPTEC. Os dados pertencem ao INPE e
  estão sujeitos aos termos e à disponibilidade do servidor.
- O MERGE pode atrasar ou revisar um dia. O script retorna código 1 quando um
  dia não existe; use `--ignore-missing` se a ausência for esperada.
- A grade é geográfica regular (esfera de raio 6.371.229 m). O NetCDF preserva
  essa definição em `crs` e nos atributos; não há reprojeção.
- Recorte por polígono mantém a **caixa envolvente** no NetCDF, com
  `_FillValue` fora do polígono. Para um recorte vetorial exato, mascare o
  NetCDF na etapa seguinte.
- Para bases muito grandes, use um recorte e/ou `--append`; o GRIB é apagado
  após cada conversão para não acumular arquivos.

## Licença

Código sob licença [MIT](LICENSE). Dados MERGE/CPTEC: consulte os termos do
INPE em <https://data.inpe.br/dados/merge/>.
