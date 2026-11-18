"""Lectura de URLs de imágenes desde la hoja compartida de productos."""

from __future__ import annotations

import csv
import io
from zipfile import BadZipFile
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

from openpyxl import load_workbook


class ImageUrlsError(RuntimeError):
    """No fue posible obtener las URLs de imágenes para un SKU padre."""


@dataclass(frozen=True)
class ProductImageUrls:
    sku_parent: str
    main: str
    secondary: str
    secondary_1: str


def _normalize_header(value: str) -> str:
    return " ".join(value.strip().casefold().split())


def _find_column(fieldnames: list[str], expected: str) -> str:
    normalized_expected = _normalize_header(expected)
    for fieldname in fieldnames:
        if _normalize_header(fieldname) == normalized_expected:
            return fieldname
    raise ImageUrlsError(f"La hoja de imágenes no contiene la columna '{expected}'")


def _download_url(source_url: str) -> tuple[bytes, str]:
    """Descarga una fuente de imágenes y devuelve su contenido y tipo."""
    parsed = urlparse(source_url)
    download_url = source_url
    if parsed.hostname == "docs.google.com" and "/spreadsheets/d/" in parsed.path:
        spreadsheet_id = parsed.path.split("/spreadsheets/d/", 1)[1].split("/", 1)[0]
        download_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export?format=xlsx"
    elif parsed.hostname == "drive.google.com":
        file_id = parse_qs(parsed.query).get("id", [""])[0]
        if not file_id and "/file/d/" in parsed.path:
            file_id = parsed.path.split("/file/d/", 1)[1].split("/", 1)[0]
        if file_id:
            download_url = f"https://drive.google.com/uc?export=download&id={file_id}"

    request = Request(download_url, headers={"User-Agent": "PlanillasWalmart/0.3"})
    with urlopen(request, timeout=20) as response:  # noqa: S310 - URL ingresada/configurada por el usuario
        return response.read(), response.headers.get("Content-Type", "")


def _rows_from_xlsx(content: bytes) -> list[dict[str, str]]:
    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    worksheet = workbook.active
    rows = worksheet.iter_rows(values_only=True)
    headers = [str(value or "") for value in next(rows, ())]
    return [
        {headers[index]: str(value or "") for index, value in enumerate(row) if index < len(headers)}
        for row in rows
    ]


def fetch_image_urls(source_url: str, sku_parent: str) -> ProductImageUrls:
    """Busca las tres URLs de imagen por el SKU padre en CSV o Excel."""
    normalized_sku = sku_parent.strip().casefold()
    if not normalized_sku:
        raise ImageUrlsError("Ingresa el SKU padre numérico para buscar las imágenes")

    try:
        content, content_type = _download_url(source_url)
    except OSError as error:
        raise ImageUrlsError(
            "No se pudo leer la hoja de imágenes. Intenta nuevamente."
        ) from error

    is_xlsx = source_url.casefold().split("?", 1)[0].endswith((".xlsx", ".xlsm")) or "spreadsheetml" in content_type.casefold()
    try:
        if is_xlsx:
            rows = _rows_from_xlsx(content)
            fieldnames = list(rows[0]) if rows else []
        else:
            reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
            fieldnames = reader.fieldnames or []
            rows = list(reader)
    except (BadZipFile, UnicodeDecodeError, ValueError, KeyError) as error:
        raise ImageUrlsError("El archivo de imágenes no es un CSV o Excel válido.") from error
    sku_column = _find_column(fieldnames, "SKU")
    main_column = _find_column(fieldnames, "URL JPG 1")
    secondary_column = _find_column(fieldnames, "URL JPG 2")
    secondary_1_column = _find_column(fieldnames, "URL JPG 3")

    for row in rows:
        row_sku = (row.get(sku_column) or "").strip()
        if row_sku.casefold() != normalized_sku:
            continue

        urls = ProductImageUrls(
            sku_parent=row_sku,
            main=(row.get(main_column) or "").strip(),
            secondary=(row.get(secondary_column) or "").strip(),
            secondary_1=(row.get(secondary_1_column) or "").strip(),
        )
        missing = [
            label
            for label, value in (
                ("URL JPG 1", urls.main),
                ("URL JPG 2", urls.secondary),
                ("URL JPG 3", urls.secondary_1),
            )
            if not value
        ]
        if missing:
            raise ImageUrlsError(
                f"El SKU padre {row_sku} no tiene completa la información: {', '.join(missing)}."
            )
        return urls

    raise ImageUrlsError(
        f"No se encontró el SKU padre {sku_parent.strip()} en la hoja de imágenes"
    )
