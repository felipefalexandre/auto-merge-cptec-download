# Manual do auto-merge-cptec-download

Manual completo da automação para download, recorte e conversão da
precipitação diária **MERGE/CPTEC/INPE** de GRIB2 para NetCDF.

- Repositório: <https://github.com/felipefalexandre/auto-merge-cptec-download>
- Dados: <https://data.inpe.br/dados/merge/>
- Versão: 1.0.0

---

## Sumário

1. [Visão geral](#1-visão-geral)
2. [Requisitos](#2-requisitos)
3. [Instalação](#3-instalação)
4. [Conceitos importantes](#4-conceitos-importantes)
5. [Referência da linha de comando](#5-referência-da-linha-de-comando)
6. [Exemplos de uso](#6-exemplos-de-uso)
7. [Automação (cron, systemd, Windows)](#7-automação-cron-systemd-windows)
8. [Formato do NetCDF](#8-formato-do-netcdf)
9. [Logs, códigos de saída e idempotência](#9-logs-códigos-de-saída-e-idempotência)
10. [Solução de problemas](#10-solução-de-problemas)
11. [Proveniência e reprodutibilidade](#11-proveniência-e-reprodutibilidade)
12. [Desenvolvimento](#12-desenvolvimento)
13. [Licença e citação](#13-licença-e-citação)

---

## 1. Visão geral

O fluxo de cada dia é:

```mermaid
flowchart LR
    A[Data alvo] --> B{Arquivo já existe?}
    B -- append e data presente --> Z[Ignora]
    B -- não --> C[Baixa GRIB2 via HTTPS]
    C --> D[Seleciona banda PREC]
    D --> E{Recorte?}
    E -- caixa --> F[Janela por centro de célula]
    E -- polígono --> G[Máscara all_touched]
    E -- nenhum --> H[Grade completa]
    F --> I[NetCDF diário]
    G --> I
    H --> I
    I --> J{Modo}
    J -- append --> K[Acrescenta à base]
    J -- intervalo --> L[Concatena todos os dias]
    J -- dia único --> M[Arquivo final]
    K --> N[Remove GRIB2]
    L --> N
    M --> N
```

Características principais:

- **Padrão:** processa o dia anterior (`hoje - 1`) na data local da máquina.
- **Intervalo inclusivo:** `--start` e `--end`, atravessando meses e anos.
- **Recorte antes da conversão:** o GRIB é lido somente na janela de interesse.
- **Polígono all_touched:** células de 0,1° tocadas pelo polígono são mantidas.
- **Concatenação:** um intervalo gera um único NetCDF com eixo `time`.
- **Append idempotente:** datas já presentes não são baixadas nem duplicadas.
- **Limpeza:** o GRIB2 é removido após cada conversão bem-sucedida.
- **Proveniência:** URL, SHA-256, comando, recorte e data de processamento.

## 2. Requisitos

- Python **3.9+** (recomendado 3.10–3.12).
- Acesso HTTPS a `ftp.cptec.inpe.br`.
- Espaço em disco para os NetCDF (o GRIB é temporário).
- `rasterio` com o driver **GRIB** do GDAL.
- Dependências Python: `numpy`, `requests`, `rasterio`, `netCDF4`,
  `shapely`, `pyshp`.

Verificação rápida:

```bash
python -c "import rasterio, netCDF4, shapely; print(rasterio.__version__, netCDF4.__version__)"
python -c "import rasterio; print(rasterio.open('arquivo.grib2').count)"  # em um GRIB existente
```

As rodas do PyPI para `rasterio` incluem o driver GRIB. Se estiver usando uma
instalação de GDAL do sistema sem GRIB, instale o plugin/complete o GDAL ou
use o ambiente conda indicado abaixo.

## 3. Instalação

### 3.1 Linux/macOS com venv

```bash
git clone https://github.com/felipefalexandre/auto-merge-cptec-download.git
cd auto-merge-cptec-download

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .

merge-cptec --version
merge-cptec --help
```

### 3.2 Windows com PowerShell

```powershell
git clone https://github.com/felipefalexandre/auto-merge-cptec-download.git
cd auto-merge-cptec-download

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .

merge-cptec --version
```

Se o PowerShell bloquear a ativação:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### 3.3 Conda

```bash
conda create -n merge-cptec -c conda-forge python=3.12 \
  rasterio netcdf4 shapely pyshp requests numpy
conda activate merge-cptec
pip install -e .
```

### 3.4 Sem instalar (atalho)

```bash
python merge_cptec.py --help
python merge_cptec.py --date 2026-12-01 --output-dir ./dados/merge
```

### 3.5 Atualização

```bash
cd auto-merge-cptec-download
git pull
source .venv/bin/activate
pip install -e .
```

## 4. Conceitos importantes

### 4.1 Data padrão

Sem `--date`, `--start` ou `--end`, o script usa **o dia anterior** à data da
máquina:

```bash
merge-cptec --output-dir /dados/merge --append
```

Isso é pensado para cron: execute de manhã e baixe o dia anterior.

Formatos aceitos: `YYYY-MM-DD`, `YYYYMMDD`, `hoje`, `ontem`.

### 4.2 Intervalo

`--start` e `--end` são **inclusivos** e podem atravessar anos:

```bash
merge-cptec --start 2025-12-30 --end 2026-01-02
```

- Só `--start`: processa aquela data.
- Só `--end`: processa aquela data.
- `--date` não pode ser combinado com `--start`/`--end`.

### 4.3 Recorte por caixa (`--lonlatbox`)

Ordem: **oeste leste sul norte**, em graus, EPSG:4326.

```bash
merge-cptec --date 2026-12-01 --lonlatbox -60 -45 -20 -5
```

- Mantém as células cujo **centro** está dentro da caixa.
- A grade de saída continua regular, de 0,1°, sem linhas/colunas extras.
- Aceita espaço, vírgula ou `--lonlatbox=...`:

```bash
merge-cptec --lonlatbox "-60,-45,-20,-5" ...
merge-cptec --lonlatbox=-60,-45,-20,-5 ...
```

### 4.4 Recorte por polígono (`--polygon`)

```bash
merge-cptec --date 2026-12-01 --polygon areas/minha_area.geojson
merge-cptec --date 2026-12-01 --polygon areas/minha_area.shp
merge-cptec --date 2026-12-01 --polygon "POLYGON ((-52 -19, -46 -19, -46 -12, -52 -12, -52 -19))"
```

- Usa `all_touched=True`: **qualquer célula tocada** pelo polígono é mantida.
- O NetCDF é retangular (caixa envolvente do polígono); as células fora do
  polígono recebem `_FillValue = -9999`.
- Vários polígonos no arquivo são unidos (`MultiPolygon`).
- CRS de entrada: **EPSG:4326** (WGS84). Reprojete antes se necessário.
- Para máscara vetorial exata (borda recortada), aplique um `mask` no NetCDF
  depois; o dado bruto é preservado na caixa envolvente.

### 4.5 GRIB2, .ctl e .idx

- O GRIB2 é obrigatório e contém a banda `PREC`.
- `.ctl` e `.idx` são metadados auxiliares; não são necessários para converter.
- Use `--metadata` para baixá-los e guardá-los em `<output-dir>/metadata/`.
- Por padrão, o GRIB2 é apagado após a conversão. Use `--keep-grib` para
  guardá-lo em `<output-dir>/grib/`.

### 4.6 Concatenação e append

- **Intervalo sem `--append`:** cada dia é convertido e depois concatenado em
  um único arquivo `MERGE_CPTEC_INICIO_FIM[_recorte].nc`. Os NetCDF diários
  são removidos ao final (use `--keep-daily` para mantê-los).
- **`--append`:** a base padrão é `MERGE_CPTEC_BASE[_recorte].nc`. Cada dia é
  acrescentado ao eixo `time`; datas já presentes são ignoradas.
- **Backfill:** se uma data mais antiga for adicionada depois, a base é
  reescrita em ordem cronológica.
- **`--append --overwrite`:** reconstrói a base em um arquivo temporário e só
  substitui a base antiga se a execução terminar sem falhas (ou se
  `--ignore-missing` estiver ativo). Em caso de erro, a base anterior é
  preservada.

### 4.7 Nomes automáticos

| Situação | Nome |
|---|---|
| Dia único, sem recorte | `MERGE_CPTEC_20261201.nc` |
| Dia único, caixa | `MERGE_CPTEC_20261201_bbox.nc` |
| Dia único, polígono | `MERGE_CPTEC_20261201_poly.nc` |
| Intervalo, caixa | `MERGE_CPTEC_20261101_20261130_bbox.nc` |
| Base incremental, polígono | `MERGE_CPTEC_BASE_poly.nc` |
| Com `--suffix cerrado` | `..._bbox_cerrado.nc` |

`--output` substitui o nome automático. Se não terminar em `.nc`, a extensão
é adicionada.

## 5. Referência da linha de comando

```text
merge-cptec [opções]
```

### Datas

| Opção | Descrição |
|---|---|
| `--date`, `--data DATA` | Data única (`YYYY-MM-DD`, `YYYYMMDD`, `hoje`, `ontem`). Padrão: ontem. |
| `--start`, `--data-inicial DATA` | Data inicial inclusive. |
| `--end`, `--data-final DATA` | Data final inclusive. |

### Recorte

| Opção | Descrição |
|---|---|
| `--lonlatbox`, `--caixa W E S N` | Caixa oeste, leste, sul, norte (graus). Aceita vírgulas. |
| `--polygon`, `--poligono ARQUIVO_OU_WKT` | GeoJSON, Shapefile ou WKT em EPSG:4326, `all_touched=True`. |

Use **apenas um** dos dois.

### Saída

| Opção | Descrição |
|---|---|
| `--output-dir`, `--diretorio-saida DIR` | Diretório de saída (padrão `./dados/merge`; env `MERGE_OUTPUT_DIR`). |
| `--output`, `--saida ARQUIVO` | Caminho exato do NetCDF final ou da base com `--append`. |
| `--suffix TEXTO` | Sufixo extra nos nomes automáticos. |
| `--append`, `--juntar` | Acrescenta à base sem duplicar datas. |
| `--overwrite`, `--sobrescrever` | Com `--append`, reconstrói a base com segurança. |
| `--skip-existing` | Sem `--append`, não processa se o arquivo final já existe. |
| `--keep-daily` | Em intervalos, mantém os NetCDF diários após concatenar. |

### Processamento

| Opção | Descrição |
|---|---|
| `--keep-grib` | Mantém o GRIB2 em `<output-dir>/grib/`. |
| `--metadata` | Baixa `.ctl` e `.idx` para `<output-dir>/metadata/`. |
| `--ignore-missing` | Não retorna erro quando um dia não existe no servidor. |
| `--dry-run`, `--simular` | Mostra datas, URLs e destino sem baixar. |
| `--base-url URL` | URL base alternativa (env `MERGE_BASE_URL`). |
| `--timeout SEG` | Timeout HTTP (padrão 120). |
| `--retries N` | Tentativas de rede (padrão 3). |
| `--log-file ARQUIVO` | Grava o log também em arquivo. |
| `--verbose` | Log DEBUG. |
| `--version` | Mostra a versão. |

## 6. Exemplos de uso

### 6.1 Dia anterior (cron)

```bash
merge-cptec --output-dir /dados/merge --append
```

### 6.2 Data específica

```bash
merge-cptec --date 2026-12-01 --output-dir /dados/merge
```

### 6.3 Intervalo de um mês

```bash
merge-cptec --start 2026-11-01 --end 2026-11-30 \
  --output-dir /dados/merge
```

### 6.4 Intervalo com caixa e concatenação

```bash
merge-cptec --start 2026-11-01 --end 2026-11-30 \
  --lonlatbox -60 -45 -20 -5 \
  --output-dir /dados/merge
# -> MERGE_CPTEC_20261101_20261130_bbox.nc
```

### 6.5 Base incremental com polígono

```bash
merge-cptec --start 2026-11-01 --end 2026-11-30 \
  --polygon examples/polygon.geojson \
  --append --suffix minha_area \
  --output-dir /dados/merge
# -> MERGE_CPTEC_BASE_poly_minha_area.nc
```

### 6.6 Backfill (preencher buraco histórico)

```bash
# A base já tem dezembro; acrescenta novembro sem duplicar.
merge-cptec --start 2026-11-01 --end 2026-11-30 \
  --append --output-dir /dados/merge
```

### 6.7 Reconstruir a base

```bash
merge-cptec --start 2026-01-01 --end 2026-12-01 \
  --append --overwrite \
  --lonlatbox -60 -45 -20 -5 \
  --output-dir /dados/merge
```

A base antiga só é substituída se não houver falhas. Com `--ignore-missing`,
a reconstrução é publicada mesmo com dias ausentes.

### 6.8 Baixar todos os dias de 2018 até hoje (backfill grande)

```bash
merge-cptec --start 2018-01-01 --end ontem \
  --append --lonlatbox -74 -34 -34 6 \
  --output-dir /dados/merge \
  --log-file /dados/merge/backfill.log
```

O script processa sequencialmente e remove cada GRIB após a conversão.

### 6.9 Preservar GRIB e metadados

```bash
merge-cptec --date 2026-12-01 \
  --keep-grib --metadata \
  --output-dir /dados/merge
```

### 6.10 Simular

```bash
merge-cptec --start 2026-11-01 --end 2026-11-05 \
  --lonlatbox -60 -45 -20 -5 --dry-run
```

### 6.11 Pular período já processado

```bash
merge-cptec --start 2026-11-01 --end 2026-11-30 \
  --skip-existing --output-dir /dados/merge
```

### 6.12 Saída com nome explícito

```bash
merge-cptec --date 2026-12-01 \
  --output /dados/merge/chuva_20261201.nc
```

## 7. Automação (cron, systemd, Windows)

### 7.1 Cron no Linux

Edite com `crontab -e`:

```cron
SHELL=/bin/bash
PATH=/usr/local/bin:/usr/bin:/bin
MAILTO=""

30 6 * * * cd /opt/auto-merge-cptec && \
  /usr/bin/flock -n /tmp/merge-cptec.lock \
  .venv/bin/merge-cptec --output-dir /dados/merge --append \
  --lonlatbox -74 -34 -34 6 >> /dados/merge/cron.log 2>&1
```

- `flock` evita duas execuções simultâneas.
- O horário deve ser depois da publicação do dia anterior; 06:30 é um exemplo.
- Use caminhos absolutos.
- Se preferir, use `deploy/crontab.example`.

### 7.2 systemd

Arquivos prontos:

- `deploy/merge-cptec.service`
- `deploy/merge-cptec.timer`
- `deploy/merge-cptec.env.example`
- `deploy/run-merge.sh`
- `deploy/logrotate.example`

Instalação:

```bash
sudo useradd --system --home /opt/auto-merge-cptec --shell /usr/sbin/nologin merge
sudo mkdir -p /opt/auto-merge-cptec /dados/merge
sudo chown -R merge:merge /opt/auto-merge-cptec /dados/merge

sudo cp deploy/merge-cptec.service deploy/merge-cptec.timer /etc/systemd/system/
sudo cp deploy/merge-cptec.env.example /etc/merge-cptec.env
sudo editor /etc/merge-cptec.env

sudo systemctl daemon-reload
sudo systemctl enable --now merge-cptec.timer
systemctl list-timers merge-cptec.timer
```

Execução manual e logs:

```bash
sudo systemctl start merge-cptec.service
journalctl -u merge-cptec.service -n 100 --no-pager
journalctl -u merge-cptec.service -f
```

O `run-merge.sh` monta o comando a partir de:

- `APP_DIR` (padrão `/opt/auto-merge-cptec`)
- `OUTPUT_DIR` (padrão `/dados/merge`)
- `MERGE_LONLATBOX` **ou** `MERGE_POLYGON`
- `PYTHON_BIN` (opcional)

Ele já usa `--append` e `--log-file`.

### 7.3 Windows Task Scheduler

No Agendador de Tarefas:

1. Criar tarefa básica, diária, às 06:30.
2. Ação: iniciar programa.
3. Programa:
   `C:\caminho\auto-merge-cptec-download\.venv\Scripts\merge-cptec.exe`
4. Argumentos:
   `--output-dir C:\dados\merge --append --lonlatbox -74 -34 -34 6 --log-file C:\dados\merge\merge-cptec.log`
5. Iniciar em: `C:\caminho\auto-merge-cptec-download`

Ou via `schtasks` (ajuste os caminhos):

```powershell
schtasks /Create /TN "MERGE CPTEC" /SC DAILY /ST 06:30 /F `
  /TR '"C:\auto-merge-cptec-download\.venv\Scripts\merge-cptec.exe" --output-dir C:\dados\merge --append --lonlatbox -74 -34 -34 6 --log-file C:\dados\merge\merge-cptec.log'
```

### 7.4 Logrotate

Instale `deploy/logrotate.example` em `/etc/logrotate.d/merge-cptec` e ajuste o
caminho. O log também pode ser redirecionado pelo cron.

### 7.5 Estratégia recomendada

1. **Primeira carga:** baixe um período com `--append` e `--lonlatbox` ou
   `--polygon` para reduzir o tamanho.
2. **Rotina diária:** cron/systemd com `--append` e sem `--date`.
3. **Buracos:** rode um intervalo com `--append`; datas existentes são puladas.
4. **Revisões:** `--append --overwrite` para reconstruir, ou apague o arquivo
   diário e rode sem `--append`.

## 8. Formato do NetCDF

Exemplo de cabeçalho:

```text
netcdf MERGE_CPTEC_20261201_bbox {
dimensions:
    time = UNLIMITED ; // (1 currently)
    lat = 150 ;
    lon = 151 ;
variables:
    double time(time) ;
        time:units = "days since 1970-01-01 00:00:00" ;
        time:calendar = "standard" ;
    double lat(lat) ;
        lat:units = "degrees_north" ;
    double lon(lon) ;
        lon:units = "degrees_east" ;
    int crs ;
        crs:grid_mapping_name = "latitude_longitude" ;
        crs:semi_major_axis = 6371229. ;
    float prec(time, lat, lon) ;
        prec:_FillValue = -9999.f ;
        prec:units = "mm" ;
        prec:standard_name = "precipitation_amount" ;
        prec:cell_methods = "time: sum" ;
}
```

### 8.1 Eixo temporal

- Valor CF em **dias desde 1970-01-01 00:00:00**, sempre às **12:00 UTC**.
- Corresponde ao `tdef ... 12Z... 24hr` do arquivo `.ctl` do INPE.
- O acumulado representa 24 h; a convenção de horário é a do produto.

### 8.2 Valores

- `prec` em **mm** (`1 kg m⁻² = 1 mm`).
- `float32`, compressão `zlib` nível 4 + `shuffle`.
- Células sem dado ou fora do polígono: `-9999`.
- O oceano pode ter `0` onde o produto não indica chuva.

### 8.3 Leitura com xarray

```python
import xarray as xr

ds = xr.open_dataset("MERGE_CPTEC_20261101_20261130_bbox.nc")
print(ds)
print(ds.prec.sel(time="2026-11-15", method="nearest").values)

# Série temporal em um ponto:
ponto = ds.prec.sel(lat=-15.0, lon=-47.0, method="nearest")
print(ponto.to_pandas())
```

### 8.4 Leitura com netCDF4

```python
from netCDF4 import Dataset, num2date

with Dataset("MERGE_CPTEC_20261201.nc") as nc:
    print(nc.variables["prec"].shape)
    tempos = num2date(
        nc.variables["time"][:],
        nc.variables["time"].units,
        nc.variables["time"].calendar,
    )
    print(tempos)
```

### 8.5 NCO/CDO

```bash
ncdump -h arquivo.nc
cdo timsum arquivo.nc acumulado.nc      # soma dos dias
cdo fldmean arquivo.nc serie_media.nc   # média espacial por dia
```

### 8.6 QGIS/GDAL

O NetCDF pode ser aberto no QGIS como raster (variável `prec`). Para uma data
específica, selecione a banda correspondente ao índice do eixo `time`.

## 9. Logs, códigos de saída e idempotência

### 9.1 Códigos de saída

| Código | Significado |
|---|---|
| `0` | Sucesso, tudo já existia, `--dry-run` ou apenas dias ausentes com `--ignore-missing`. |
| `1` | Falha de rede, conversão, escrita, dia ausente sem `--ignore-missing` etc. |
| `2` | Erro de argumento da linha de comando. |
| `130` | Interrompido com Ctrl+C. |

### 9.2 Idempotência

- `--append`: se a data já está na base, ela é pulada **antes do download**.
- `--append`: a base é atualizada ao final de cada dia, então uma falha no
  meio do período não perde os dias anteriores.
- `--append --overwrite`: usa um arquivo `.stage.nc`; a base antiga permanece
  intacta se houver falha.
- `--skip-existing` (sem append): se o arquivo final existe, nada é feito.

### 9.3 Log

```bash
merge-cptec ... --log-file /dados/merge/merge-cptec.log --verbose
```

O log é escrito em UTF-8. No Windows, se o console mostrar acentos errados,
use `chcp 65001` ou consulte o arquivo de log.

## 10. Solução de problemas

### 10.1 HTTP 404 / arquivo não encontrado

O dia ainda não foi publicado, é futuro ou houve mudança no servidor.

- Confirme no navegador a URL mostrada no log.
- Use uma data mais antiga.
- Use `--ignore-missing` se a ausência for esperada.
- O INPE pode atrasar a publicação; rode novamente mais tarde.

### 10.2 `RasterioIOError: not recognized as a supported file format`

O GDAL não tem o driver GRIB.

```bash
python -c "import rasterio; print(rasterio.__version__)"
```

- Prefira as rodas do PyPI (`pip install rasterio`).
- No conda: `conda install -c conda-forge rasterio gdal`.
- Em Linux com GDAL do sistema, instale o pacote com suporte a GRIB
  (por exemplo `libgdal-grib`/`gdal-grib`).

### 10.3 Erro de SSL/certificado ou proxy

```bash
python -m pip install --upgrade certifi requests
export HTTPS_PROXY=http://seu-proxy:8080
export HTTP_PROXY=http://seu-proxy:8080
```

No Windows, use `$env:HTTPS_PROXY="..."` no PowerShell.

### 10.4 `GridMismatchError`

A base existente foi criada com outro recorte (ou grade completa) e não pode
ser concatenada.

- Use um `--suffix` diferente para cada recorte.
- Use outro `--output`.
- Ou reconstrua a base com `--append --overwrite`.

### 10.5 `PermissionError` no diretório de saída

Use um diretório gravável pelo usuário do cron/serviço:

```bash
sudo chown -R merge:merge /dados/merge
```

### 10.6 Disco cheio

- Use recorte (`--lonlatbox`/`--polygon`).
- O GRIB já é removido por padrão; confirme que não usou `--keep-grib`.
- Remova NetCDF diários antigos se usou `--keep-daily`.
- O NetCDF usa compressão, mas a grade completa ainda ocupa espaço.

### 10.7 Pouca memória

O recorte é feito na janela do GRIB e a concatenação é feita dia a dia, sem
carregar o período inteiro. Para bases enormes, prefira `--append` e um
recorte.

### 10.8 Acentuação estranha no console

O Windows pode usar uma página de código antiga:

```powershell
chcp 65001
$env:PYTHONUTF8="1"
```

O conteúdo do NetCDF e do log é UTF-8.

### 10.9 `--lonlatbox` com valores negativos

Funciona com espaço:

```bash
merge-cptec --lonlatbox -60 -45 -20 -5 ...
```

Se o shell interpretar os valores como opções, use a forma com vírgulas:

```bash
merge-cptec --lonlatbox=-60,-45,-20,-5 ...
```

### 10.10 O polígono não intersecta a grade

Verifique se as coordenadas estão em EPSG:4326 e se o polígono está dentro da
cobertura do MERGE (aproximadamente 120°W–20°W, 60°S–32°N). O log mostra os
`bounds` do polígono.

### 10.11 Metadado `.ctl`/`.idx` indisponível

É apenas um aviso; o GRIB e a conversão continuam. Os metadados não são
necessários.

### 10.12 Base com buraco de datas

Rode o intervalo faltante com `--append`; datas já existentes são puladas.
Para conferir:

```python
from netCDF4 import Dataset, num2date
with Dataset("MERGE_CPTEC_BASE.nc") as nc:
    print(num2date(nc["time"][:], nc["time"].units, nc["time"].calendar))
```

## 11. Proveniência e reprodutibilidade

Cada NetCDF diário guarda:

- `source_url`: URL exata do GRIB2.
- `source_file`: nome do GRIB2.
- `source_checksum`: SHA-256 do GRIB baixado.
- `merge_processing_command`: comando usado.
- `merge_processing_software`: versão do script.
- `merge_processed_at`: instante UTC do processamento.
- `clip_type`, `clip_all_touched`, `clip_wkt`, `clip_lonlatbox`.
- `grib_element`, `grib_unit`, `grib_ref_time`, `grib_ids`, etc.
- `history`: linha de histórico CF.

Isso permite reproduzir e auditar a conversão. O GRIB original só é mantido
com `--keep-grib`.

## 12. Desenvolvimento

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

pytest -q -m "not integration"
pytest -q -m integration          # requer MERGE_RUN_INTEGRATION=1
```

Estrutura:

```text
mergecptec/
├── cli.py          # argparse, logging, ponto de entrada
├── pipeline.py     # fluxo, append, concatenação, limpeza
├── download.py     # requests, retry, validação do GRIB
├── grib.py         # seleção da banda PREC e leitura
├── geo.py          # caixa, polígono, all_touched, CRS
├── store.py        # NetCDF4, CF, concatenação, ordenação
└── dates.py        # datas, intervalo, eixo CF
```

Para adicionar outro recorte, implemente em `geo.py` e devolva um `ClipSpec`.
Para outro produto GRIB, ajuste `grib.find_precip_band` e os atributos em
`store._default_attrs`.

## 13. Licença e citação

Código: [MIT](../LICENSE).

Dados: INPE/CPTEC. Consulte <https://data.inpe.br/dados/merge/> e cite:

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

Este projeto não é oficial do INPE/CPTEC e não se responsabiliza pela
disponibilidade, qualidade ou termos de uso dos dados.
