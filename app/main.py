from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from urllib.parse import quote, urlencode
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.database import get_connection, initialize_database
from app.services.campaigns import (
    VALID_STATUSES,
    create_campaign,
    get_campaign,
    list_campaigns,
    update_status,
)
from app.services.ean import generate_ean13_massive, validate_ean13
from app.services.files import save_upload
from app.services.image_urls import ImageUrlsError, ProductImageUrls, fetch_image_urls
from app.services.mercado_libre import (
    MercadoLibreItem,
    MercadoLibreSourceError,
    MERCADO_LIBRE_OPTIONS,
    fetch_mercado_libre_items,
)
from app.services.source_products import (
    ProductVariant,
    SourceProduct,
    SourceProductsError,
    fetch_products,
    get_product_by_sku_ml,
)
from app.services.templates import (
    TemplateProcessingError,
    create_clean_template,
    create_filled_product_template,
)
from app.settings import Settings, get_settings


BASE_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

UPLOAD_DOCUMENT_TYPES = {"Fuente", "Plantilla Walmart"}
GENERATED_DOCUMENT_TYPE = "Plantilla limpia"
RIPHOLIA_SKU_MARKER = "-RIP-"
WARRANTY_TEXT = "Garantia del Vendedor"
WARRANTY_CONDITION = (
    "La garantía aplica si el producto se usa solamente para fines personales, no comerciales. "
    "Bajo esta condición, el pantalón clínico cuenta con una garantía legal de 6 meses "
    "(según la ley chilena) ante fallas de fábrica como costuras descosidas, cierres o "
    "broches defectuosos, dando derecho a cambio o devolución del dinero. Esta garantía "
    "no cubre el desgaste natural por el uso diario, daños por mal lavado (como manchas "
    "de cloro), quemaduras de plancha, enganches accidentales ni el uso de la prenda para "
    "fines comerciales o de lucro"
)
ALPARGATAS_WARRANTY_CONDITION = (
    "Garant\u00eda legal por fallas de fabricaci\u00f3n, con un plazo de 6 meses desde la recepci\u00f3n del producto. "
    "\u00bfQu\u00e9 cubre? Defectos de fabricaci\u00f3n, como costuras descosidas, desprendimiento prematuro de la suela, "
    "fallas en las uniones entre la suela y el tejido o defectos en los materiales que afecten el uso normal de las alpargatas. "
    "Tus opciones: Cambio del producto o devoluci\u00f3n del dinero, seg\u00fan tu elecci\u00f3n. "
    "Exclusiones: No cubre desgaste natural de la suela, deterioro por uso prolongado, da\u00f1os por lavado inadecuado, "
    "exposici\u00f3n excesiva al agua o al calor, deformaciones por uso incorrecto, cortes, raspaduras o da\u00f1os accidentales "
    "derivados del uso diario, siempre que no correspondan a defectos de fabricaci\u00f3n."
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    initialize_database(settings.database_path)
    yield


app = FastAPI(
    title="Automatización de Plantillas de Productos",
    version="0.1.0",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def app_settings() -> Settings:
    return get_settings()


@app.get("/health", tags=["system"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ean-codes")
def generate_ean_codes(number_of_codes: int = 1) -> dict[str, list[str]]:
    """Genera EAN-13 únicos para mostrarlos en el formulario del producto."""
    if number_of_codes < 1 or number_of_codes > 100:
        raise HTTPException(
            status_code=400,
            detail="number_of_codes debe estar entre 1 y 100",
        )
    return {"codes": generate_ean13_massive(number_of_codes, unique=True)}


@app.get("/", response_class=HTMLResponse)
def marketplace_selector(request: Request):
    """Muestra el selector inicial de marketplaces disponibles."""
    return templates.TemplateResponse(request, "marketplaces.html", {})


@app.get("/mercado-libre", response_class=HTMLResponse)
def mercado_libre_groups(
    request: Request,
    settings: Settings = Depends(app_settings),
):
    """Muestra los grupos de seguimiento disponibles para Mercado Libre."""
    source_error = None
    pending_count = 0
    try:
        items = fetch_mercado_libre_items(
            settings.ripholia_competitivos_15_sheet_csv_url
        )
        pending_count = sum(
            item.all_uploaded_status.casefold() != "subida correctamente"
            for item in items
        )
    except MercadoLibreSourceError as error:
        source_error = str(error)

    return templates.TemplateResponse(
        request,
        "mercado_libre_groups.html",
        {
            "pending_count": pending_count,
            "source_error": source_error,
            "source_sheet_url": settings.ripholia_competitivos_15_sheet_web_url,
        },
    )


@app.get("/mercado-libre/ripholia-competitivos-15", response_class=HTMLResponse)
def mercado_libre_competitivos(
    request: Request,
    q: str = "",
    responsible: str | None = None,
    crazy_status: str | None = None,
    abizi_status: str | None = None,
    ofertas_status: str | None = None,
    settings: Settings = Depends(app_settings),
):
    """Muestra el seguimiento de publicación de Ripholia Competitivos 15%."""
    source_error = None
    product_source_error = None
    items: list[MercadoLibreItem] = []
    products: list[SourceProduct] = []
    try:
        items = fetch_mercado_libre_items(
            settings.ripholia_competitivos_15_sheet_csv_url
        )
    except MercadoLibreSourceError as error:
        source_error = str(error)
    try:
        products = fetch_products(settings.source_sheet_csv_url)
    except SourceProductsError as error:
        product_source_error = str(error)

    products_by_base_sku = {
        product.sku_base.casefold(): product for product in products
    }
    products_by_tracking_sku = {
        item.sku: products_by_base_sku.get(_mercado_libre_product_key(item.sku))
        for item in items
    }

    responsible_options = sorted(
        {item.responsible for item in items if item.responsible},
        key=str.casefold,
    )
    selected_responsible = responsible or "__all__"
    selected_items = items
    if selected_responsible == "__empty__":
        selected_items = [item for item in selected_items if not item.responsible.strip()]
    elif selected_responsible != "__all__":
        selected_items = [
            item
            for item in selected_items
            if item.responsible.casefold() == selected_responsible.casefold()
        ]

    status_filters = (
        ("crazy_status", crazy_status, "crazy_status"),
        ("abizi_status", abizi_status, "abizi_status"),
        ("ofertas_status", ofertas_status, "ofertas_status"),
    )
    for field_name, selected, _ in status_filters:
        if selected == "__empty__":
            selected_items = [
                item for item in selected_items if not getattr(item, field_name).strip()
            ]
        elif selected and selected != "__all__":
            selected_items = [
                item
                for item in selected_items
                if getattr(item, field_name).casefold() == selected.casefold()
            ]

    query = q.strip().casefold()
    if query:
        selected_items = [
            item
            for item in selected_items
            if query in item.sku.casefold()
            or query in item.responsible.casefold()
            or query in item.note.casefold()
            or (
                products_by_tracking_sku.get(item.sku)
                and (
                    query in products_by_tracking_sku[item.sku].sku_base.casefold()
                    or query in products_by_tracking_sku[item.sku].description.casefold()
                    or query in products_by_tracking_sku[item.sku].brand.casefold()
                )
            )
        ]

    sku_items = []
    for item in selected_items:
        product = products_by_tracking_sku.get(item.sku)
        if product:
            for variant in product.variants:
                sku_items.append(
                    {"product": product, "variant": variant, "tracking": item}
                )

    def options(field_name: str) -> list[str]:
        return sorted(
            {getattr(item, field_name) for item in items if getattr(item, field_name)},
            key=str.casefold,
        )

    return templates.TemplateResponse(
        request,
        "mercado_libre_products.html",
        {
            "items": selected_items,
            "sku_items": sku_items,
            "query": q,
            "group_name": "Ripholia competitivos 15%",
            "group_path": "/mercado-libre/ripholia-competitivos-15",
            "source_sheet_url": settings.ripholia_competitivos_15_sheet_web_url,
            "source_error": source_error,
            "product_source_error": product_source_error,
            "products_by_tracking_sku": products_by_tracking_sku,
            "responsible_options": responsible_options,
            "selected_responsible": selected_responsible,
            "status_filters": [
                {
                    "field": field_name,
                    "selected": selected or "__all__",
                    "options": options(field_name),
                    "label": label,
                }
                for field_name, selected, label in (
                    ("crazy_status", crazy_status, "Crazy Family"),
                    ("abizi_status", abizi_status, "Abizi"),
                    ("ofertas_status", ofertas_status, "Ofertas"),
                )
            ],
        },
    )


@app.get("/walmart", response_class=HTMLResponse)
def walmart_groups(
    request: Request,
    settings: Settings = Depends(app_settings),
):
    """Muestra los grupos de trabajo disponibles para Walmart."""
    source_error = None
    pending_count = 0
    ripholia_15_source_error = None
    ripholia_15_pending_count = 0
    alpargatas_15_source_error = None
    alpargatas_15_pending_count = 0
    albalux_15_source_error = None
    albalux_15_pending_count = 0
    albalux_35_source_error = None
    albalux_35_pending_count = 0
    alpargatas_iberia_35_duplicados_source_error = None
    alpargatas_iberia_35_duplicados_pending_count = 0
    try:
        products = fetch_products(settings.source_sheet_csv_url)
        pending_count = sum(
            len(product.variants)
            for product in products
            if not product.responsible.strip()
        )
    except SourceProductsError as error:
        source_error = str(error)
    try:
        products = fetch_products(settings.ripholia_15_sheet_csv_url)
        ripholia_15_pending_count = sum(
            len(product.variants)
            for product in products
            if not product.responsible.strip()
        )
    except SourceProductsError as error:
        ripholia_15_source_error = str(error)
    try:
        products = fetch_products(settings.alpargatas_15_sheet_csv_url)
        alpargatas_15_pending_count = sum(
            len(product.variants)
            for product in products
            if not product.responsible.strip()
        )
    except SourceProductsError as error:
        alpargatas_15_source_error = str(error)
    for group_name, csv_url in (
        ("albalux_15", settings.albalux_15_sheet_csv_url),
        ("albalux_35", settings.albalux_35_sheet_csv_url),
        (
            "alpargatas_iberia_35_duplicados",
            settings.alpargatas_iberia_35_duplicados_sheet_csv_url,
        ),
    ):
        try:
            products = fetch_products(csv_url)
            pending_count = sum(
                len(product.variants)
                for product in products
                if not product.responsible.strip()
            )
            if group_name == "albalux_15":
                albalux_15_pending_count = pending_count
            elif group_name == "albalux_35":
                albalux_35_pending_count = pending_count
            else:
                alpargatas_iberia_35_duplicados_pending_count = pending_count
        except SourceProductsError as error:
            if group_name == "albalux_15":
                albalux_15_source_error = str(error)
            elif group_name == "albalux_35":
                albalux_35_source_error = str(error)
            else:
                alpargatas_iberia_35_duplicados_source_error = str(error)

    return templates.TemplateResponse(
        request,
        "walmart_groups.html",
        {
            "pending_count": pending_count,
            "source_error": source_error,
            "ripholia_15_pending_count": ripholia_15_pending_count,
            "ripholia_15_source_error": ripholia_15_source_error,
            "alpargatas_15_pending_count": alpargatas_15_pending_count,
            "alpargatas_15_source_error": alpargatas_15_source_error,
            "albalux_15_pending_count": albalux_15_pending_count,
            "albalux_15_source_error": albalux_15_source_error,
            "albalux_35_pending_count": albalux_35_pending_count,
            "albalux_35_source_error": albalux_35_source_error,
            "alpargatas_iberia_35_duplicados_pending_count": alpargatas_iberia_35_duplicados_pending_count,
            "alpargatas_iberia_35_duplicados_source_error": alpargatas_iberia_35_duplicados_source_error,
        },
    )


@app.get("/walmart/ripholia-duplicados-35", response_class=HTMLResponse)
def walmart_group_duplicados_35(
    request: Request,
    q: str = "",
    show_all: bool = False,
    responsible: str | None = None,
    drive_status: str | None = None,
    abizi_status: str | None = None,
    crazy_status: str | None = None,
    ofertas_status: str | None = None,
    settings: Settings = Depends(app_settings),
):
    return _walmart_group(
        request,
        q=q,
        show_all=show_all,
        responsible=responsible,
        drive_status=drive_status,
        abizi_status=abizi_status,
        crazy_status=crazy_status,
        ofertas_status=ofertas_status,
        source_csv_url=settings.source_sheet_csv_url,
        source_web_url=settings.source_sheet_web_url,
        group_path="/walmart/ripholia-duplicados-35",
        group_name="Ripholia duplicados 35",
    )


@app.get("/walmart/ripholia-15", response_class=HTMLResponse)
def walmart_group_ripholia_15(
    request: Request,
    q: str = "",
    show_all: bool = False,
    responsible: str | None = None,
    drive_status: str | None = None,
    abizi_status: str | None = None,
    crazy_status: str | None = None,
    ofertas_status: str | None = None,
    settings: Settings = Depends(app_settings),
):
    return _walmart_group(
        request,
        q=q,
        show_all=show_all,
        responsible=responsible,
        drive_status=drive_status,
        abizi_status=abizi_status,
        crazy_status=crazy_status,
        ofertas_status=ofertas_status,
        source_csv_url=settings.ripholia_15_sheet_csv_url,
        source_web_url=settings.ripholia_15_sheet_web_url,
        group_path="/walmart/ripholia-15",
        group_name="Ripholia 15",
    )


@app.get("/walmart/alpargatas-15", response_class=HTMLResponse)
def walmart_group_alpargatas_15(
    request: Request,
    q: str = "",
    show_all: bool = False,
    responsible: str | None = None,
    drive_status: str | None = None,
    abizi_status: str | None = None,
    crazy_status: str | None = None,
    ofertas_status: str | None = None,
    settings: Settings = Depends(app_settings),
):
    return _walmart_group(
        request,
        q=q,
        show_all=show_all,
        responsible=responsible,
        drive_status=drive_status,
        abizi_status=abizi_status,
        crazy_status=crazy_status,
        ofertas_status=ofertas_status,
        source_csv_url=settings.alpargatas_15_sheet_csv_url,
        source_web_url=settings.alpargatas_15_sheet_web_url,
        group_path="/walmart/alpargatas-15",
        group_name="Alpargatas 15",
    )


@app.get("/walmart/albalux-15", response_class=HTMLResponse)
def walmart_group_albalux_15(
    request: Request,
    q: str = "",
    show_all: bool = False,
    responsible: str | None = None,
    drive_status: str | None = None,
    abizi_status: str | None = None,
    crazy_status: str | None = None,
    ofertas_status: str | None = None,
    settings: Settings = Depends(app_settings),
):
    return _walmart_group(
        request,
        q=q,
        show_all=show_all,
        responsible=responsible,
        drive_status=drive_status,
        abizi_status=abizi_status,
        crazy_status=crazy_status,
        ofertas_status=ofertas_status,
        source_csv_url=settings.albalux_15_sheet_csv_url,
        source_web_url=settings.albalux_15_sheet_web_url,
        group_path="/walmart/albalux-15",
        group_name="Albalux 15",
    )


@app.get("/walmart/albalux-35", response_class=HTMLResponse)
def walmart_group_albalux_35(
    request: Request,
    q: str = "",
    show_all: bool = False,
    responsible: str | None = None,
    drive_status: str | None = None,
    abizi_status: str | None = None,
    crazy_status: str | None = None,
    ofertas_status: str | None = None,
    settings: Settings = Depends(app_settings),
):
    return _walmart_group(
        request,
        q=q,
        show_all=show_all,
        responsible=responsible,
        drive_status=drive_status,
        abizi_status=abizi_status,
        crazy_status=crazy_status,
        ofertas_status=ofertas_status,
        source_csv_url=settings.albalux_35_sheet_csv_url,
        source_web_url=settings.albalux_35_sheet_web_url,
        group_path="/walmart/albalux-35",
        group_name="Albalux 35",
    )


@app.get("/walmart/alpargatas-iberia-35-duplicados", response_class=HTMLResponse)
def walmart_group_alpargatas_iberia_35_duplicados(
    request: Request,
    q: str = "",
    show_all: bool = False,
    responsible: str | None = None,
    drive_status: str | None = None,
    abizi_status: str | None = None,
    crazy_status: str | None = None,
    ofertas_status: str | None = None,
    settings: Settings = Depends(app_settings),
):
    return _walmart_group(
        request,
        q=q,
        show_all=show_all,
        responsible=responsible,
        drive_status=drive_status,
        abizi_status=abizi_status,
        crazy_status=crazy_status,
        ofertas_status=ofertas_status,
        source_csv_url=settings.alpargatas_iberia_35_duplicados_sheet_csv_url,
        source_web_url=settings.alpargatas_iberia_35_duplicados_sheet_web_url,
        group_path="/walmart/alpargatas-iberia-35-duplicados",
        group_name="Alpargatas Iberia 35 duplicados",
    )


def _walmart_group(
    request: Request,
    source_csv_url: str,
    source_web_url: str,
    group_path: str,
    group_name: str,
    q: str = "",
    show_all: bool = False,
    responsible: str | None = None,
    drive_status: str | None = None,
    abizi_status: str | None = None,
    crazy_status: str | None = None,
    ofertas_status: str | None = None,
):
    """Muestra SKU ML pendientes y permite entrar por el SKU hijo."""
    source_error = None
    products: list[SourceProduct] = []
    try:
        products = fetch_products(source_csv_url)
    except SourceProductsError as error:
        source_error = str(error)

    responsible_options = sorted(
        {
            product.responsible.strip()
            for product in products
            if product.responsible.strip()
        },
        key=str.casefold,
    )
    selected_responsible = responsible or "__unassigned__"
    status_definitions = (
        ("drive_status", "Estado/DRIVE", drive_status),
        ("abizi_status", "ABIZI", abizi_status),
        ("crazy_status", "CRAZY", crazy_status),
        ("ofertas_status", "OFERTAS", ofertas_status),
    )
    status_filters = []
    for field_name, label, selected in status_definitions:
        values = sorted(
            {getattr(product, field_name).strip() for product in products},
            key=str.casefold,
        )
        status_filters.append(
            {
                "field": field_name,
                "label": label,
                "options": values,
                "selected": selected or "__empty__",
            }
        )
    sku_items = [
        {"product": product, "variant": variant}
        for product in products
        for variant in product.variants
    ]
    if selected_responsible == "__unassigned__":
        sku_items = [item for item in sku_items if not item["product"].responsible.strip()]
    elif selected_responsible != "__all__":
        sku_items = [
            item
            for item in sku_items
            if item["product"].responsible.strip().casefold()
            == selected_responsible.casefold()
        ]
    for field_name, _, selected in status_definitions:
        selected_status = selected or "__empty__"
        if selected_status == "__all__":
            continue
        if selected_status == "__empty__":
            sku_items = [
                item for item in sku_items if not getattr(item["product"], field_name).strip()
            ]
        else:
            sku_items = [
                item
                for item in sku_items
                if getattr(item["product"], field_name).strip().casefold()
                == selected_status.casefold()
            ]
    query = q.strip().casefold()
    if query:
        sku_items = [
            item
            for item in sku_items
            if query in item["product"].sku_base.casefold()
            or query in item["variant"].sku.casefold()
            or query in item["product"].description.casefold()
            or query in item["product"].brand.casefold()
        ]
    return templates.TemplateResponse(
        request,
        "products.html",
        {
            "sku_items": sku_items,
            "query": q,
            "show_all": show_all,
            "responsible_options": responsible_options,
            "selected_responsible": selected_responsible,
            "status_filters": status_filters,
            "source_error": source_error,
            "source_sheet_url": source_web_url,
            "group_path": group_path,
            "group_name": group_name,
        },
    )


def _sku_ml_url(
    sku_ml: str, message: str | None = None, source_group: str | None = None
) -> str:
    url = f"/sku-ml/{quote(sku_ml, safe='')}"
    params = {}
    if message:
        params["message"] = message
    if source_group:
        params["source_group"] = source_group
    return f"{url}?{urlencode(params)}" if params else url


def _mercado_libre_product_key(sku_base: str) -> str:
    """Convierte el SKU de campaña RIP-101-1 al SKU base L-101-1."""
    normalized = sku_base.strip()
    if normalized.casefold().startswith("rip-"):
        return f"L-{normalized[4:]}".casefold()
    return normalized.casefold()


def _format_price(value: object) -> str:
    return f"${int(value):,}".replace(",", ".")


def _format_walmart_parent_sku(sku_base: str, *, add_rip: bool = True) -> str:
    """Formatea el SKU padre según la convención del marketplace."""
    normalized = sku_base.strip()
    if not add_rip:
        return normalized
    if RIPHOLIA_SKU_MARKER in normalized.upper():
        return normalized
    prefix, separator, suffix = normalized.partition("-")
    if not separator or not prefix or not suffix:
        return normalized
    return f"{prefix}{RIPHOLIA_SKU_MARKER}{suffix}"


def _image_sheet_sku(sku_base: str) -> str:
    """Convierte L-400-2 o L-RIP-400-2 al SKU numérico de la hoja de imágenes."""
    parts = sku_base.strip().split("-")
    if len(parts) >= 3 and parts[1].casefold() == "rip":
        return "-".join(parts[2:])
    if len(parts) >= 2 and parts[0].casefold() == "l":
        return "-".join(parts[1:])
    return sku_base.strip()


def _get_source_product(
    settings: Settings, sku_ml: str, source_group: str = "ripholia-duplicados-35"
) -> tuple[SourceProduct, ProductVariant]:
    source_csv_urls = {
        "ripholia-15": settings.ripholia_15_sheet_csv_url,
        "alpargatas-15": settings.alpargatas_15_sheet_csv_url,
        "albalux-15": settings.albalux_15_sheet_csv_url,
        "albalux-35": settings.albalux_35_sheet_csv_url,
        "alpargatas-iberia-35-duplicados": settings.alpargatas_iberia_35_duplicados_sheet_csv_url,
    }
    source_csv_url = source_csv_urls.get(source_group, settings.source_sheet_csv_url)
    try:
        return get_product_by_sku_ml(
            fetch_products(source_csv_url), sku_ml
        )
    except SourceProductsError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


def _build_product_rows(
    product: SourceProduct,
    *,
    product_name: str,
    ean_codes: list[str],
    main_image_url: str,
    image_2_url: str,
    image_3_url: str,
    long_description: str,
    short_description: str,
    warranty_text: str,
    warranty_condition: str,
    gender: str,
    color: str,
    model: str,
    variant_group_id: str,
    material: str,
    features: str,
    keywords: str,
    brand: str,
    price: Decimal,
    height_cm: Decimal,
    width_cm: Decimal,
    depth_cm: Decimal,
    shipping_weight_kg: Decimal,
    selected_variant_sku: str,
    selected_variant_size: str,
) -> list[dict[str, object]]:
    """Convierte un producto de Drive al mapeo de columnas de Vestuario."""
    rows: list[dict[str, object]] = []
    for index, variant in enumerate(product.variants):
        rows.append(
            {
                "D": variant.sku,
                "E": "EAN",
                "F": ean_codes[index],
                "G": product_name,
                "H": brand,
                "I": price,
                "J": height_cm,
                "K": "cm",
                "L": width_cm,
                "M": "cm",
                "N": depth_cm,
                "O": "cm",
                "P": shipping_weight_kg,
                "Q": 1,
                "R": "un",
                "S": "CL - Chile",
                "T": brand,
                "U": warranty_text,
                "V": main_image_url,
                "W": image_2_url,
                "X": image_3_url,
                "Y": long_description,
                "Z": short_description,
                "AA": "Nuevo",
                "AB": "Garantia del Vendedor",
                "AC": warranty_condition,
                "AD": 6,
                "AE": gender,
                "AF": color,
                "AG": material,
                "AH": model,
                "AI": features,
                "AJ": keywords,
                "AR": selected_variant_size if variant.sku.casefold() == selected_variant_sku.casefold() else variant.size,
                "AS": "Adulto",
                "EY": variant_group_id,
                "EZ": "Color",
                "FA": "Talla de ropa",
                "FB": "Sí" if index == 0 else "No",
            }
        )
    return rows


def _build_mercado_libre_rows(
    product: SourceProduct,
    *,
    product_name: str,
    ean_codes: list[str],
    condition: str,
    photo_url: str,
    description: str,
    listing_type: str,
    currency: str,
    shipping_method: str,
    shipping_cost: str,
    pickup: str,
    warranty_type: str,
    warranty_time: str,
    warranty_unit: str,
    manufacturer: str,
    model: str,
    gender: str,
    brand: str,
    color: str,
    fabric_design: str,
    neck_type: str,
    material: str,
    composition: str,
    personalized: str,
    stock: int,
    price: Decimal,
) -> list[dict[str, object]]:
    """Mapea los datos del formulario a la plantilla masiva de Mercado Libre."""
    rows: list[dict[str, object]] = []
    for index, variant in enumerate(product.variants):
        rows.append(
            {
                "A": product_name,
                "C": condition,
                "D": ean_codes[index],
                "E": color,
                "F": fabric_design,
                "G": variant.size,
                "H": photo_url,
                "I": variant.sku,
                "J": stock,
                "K": price,
                "L": currency,
                "M": description,
                "N": listing_type,
                "P": shipping_method,
                "Q": shipping_cost,
                "R": pickup,
                "S": warranty_type,
                "T": warranty_time,
                "U": warranty_unit,
                "V": manufacturer,
                "W": model,
                "X": gender,
                "Y": brand,
                "Z": neck_type,
                "AA": material,
                "AB": composition,
                "AC": personalized,
            }
        )
    return rows


@app.get("/sku-ml/{sku_ml}", response_class=HTMLResponse)
def sku_ml_detail(
    sku_ml: str,
    request: Request,
    message: str | None = None,
    source_group: str = "ripholia-duplicados-35",
    settings: Settings = Depends(app_settings),
):
    product, selected_variant = _get_source_product(settings, sku_ml, source_group)
    image_urls = None
    image_urls_error = None
    try:
        image_urls = fetch_image_urls(settings.image_sheet_csv_url, _image_sheet_sku(product.sku_base))
    except ImageUrlsError as error:
        image_urls_error = str(error)
    source_web_url = (
        settings.ripholia_15_sheet_web_url
        if source_group == "ripholia-15"
        else settings.alpargatas_15_sheet_web_url
        if source_group == "alpargatas-15"
        else settings.albalux_15_sheet_web_url
        if source_group == "albalux-15"
        else settings.albalux_35_sheet_web_url
        if source_group == "albalux-35"
        else settings.alpargatas_iberia_35_duplicados_sheet_web_url
        if source_group == "alpargatas-iberia-35-duplicados"
        else settings.ripholia_competitivos_15_sheet_web_url
        if source_group == "mercado-libre-ripholia-15"
        else settings.source_sheet_web_url
    )
    group_path = (
        "/walmart/ripholia-15"
        if source_group == "ripholia-15"
        else "/walmart/alpargatas-15"
        if source_group == "alpargatas-15"
        else "/walmart/albalux-15"
        if source_group == "albalux-15"
        else "/walmart/albalux-35"
        if source_group == "albalux-35"
        else "/walmart/alpargatas-iberia-35-duplicados"
        if source_group == "alpargatas-iberia-35-duplicados"
        else "/mercado-libre/ripholia-competitivos-15"
        if source_group == "mercado-libre-ripholia-15"
        else "/walmart/ripholia-duplicados-35"
    )
    group_name = (
        "Ripholia 15"
        if source_group == "ripholia-15"
        else "Alpargatas 15"
        if source_group == "alpargatas-15"
        else "Albalux 15"
        if source_group == "albalux-15"
        else "Albalux 35"
        if source_group == "albalux-35"
        else "Alpargatas Iberia 35 duplicados"
        if source_group == "alpargatas-iberia-35-duplicados"
        else "Ripholia competitivos 15%"
        if source_group == "mercado-libre-ripholia-15"
        else "Ripholia duplicados 35"
    )
    with get_connection(settings.database_path) as connection:
        template_category = (
            "MercadoLibre-UniformesMedicos"
            if source_group == "mercado-libre-ripholia-15"
            else "Vestuario"
        )
        template = connection.execute(
            "SELECT id, original_name, stored_name, uploaded_at "
            "FROM walmart_templates WHERE category = ? ORDER BY id DESC LIMIT 1",
            (template_category,),
        ).fetchone()
        if template and not (settings.uploads_dir / Path(template["stored_name"]).name).is_file():
            template = None
        outputs = connection.execute(
            "SELECT id, original_name, created_at FROM product_outputs "
            "WHERE sku_base = ? ORDER BY id DESC",
            (product.sku_base,),
        ).fetchall()
    return templates.TemplateResponse(
        request,
        "mercado_libre_product_detail.html"
        if source_group == "mercado-libre-ripholia-15"
        else "product_detail.html",
        {
            "product": product,
            "selected_variant": selected_variant,
            "walmart_parent_sku": _format_walmart_parent_sku(
                product.sku_base,
                add_rip=source_group != "alpargatas-15",
            ),
            "image_sheet_sku": _image_sheet_sku(product.sku_base),
            "image_urls": image_urls,
            "image_urls_error": image_urls_error,
            "template": template,
            "outputs": outputs,
            "message": message,
            "price_display": _format_price(product.price),
            "source_sheet_url": source_web_url,
            "source_group": source_group,
            "group_path": group_path,
            "group_name": group_name,
            "default_warranty_condition": (
                ALPARGATAS_WARRANTY_CONDITION
                if source_group == "alpargatas-15"
                else WARRANTY_CONDITION
            ),
            "legacy_warranty_condition": WARRANTY_CONDITION,
            "is_mercado_libre": source_group == "mercado-libre-ripholia-15",
            "template_category": template_category,
            "marketplace_options": MERCADO_LIBRE_OPTIONS,
        },
    )


@app.get("/products/{sku_base}")
def legacy_product_link(sku_base: str, settings: Settings = Depends(app_settings)):
    """Mantiene los enlaces de la versión anterior durante la transición."""
    try:
        products = fetch_products(settings.source_sheet_csv_url)
        product = next(
            item for item in products if item.sku_base.casefold() == sku_base.casefold()
        )
    except (SourceProductsError, StopIteration) as error:
        raise HTTPException(status_code=404, detail="No se encontró el producto") from error
    return RedirectResponse(_sku_ml_url(product.variants[0].sku), status_code=303)


@app.post("/walmart-templates")
async def upload_walmart_template(
    return_sku_ml: str | None = Form(None),
    file: UploadFile = File(...),
    settings: Settings = Depends(app_settings),
):
    try:
        stored_name = await save_upload(
            file,
            settings.uploads_dir,
            max_bytes=settings.max_upload_mb * 1024 * 1024,
        )
    except ValueError as error:
        if return_sku_ml:
            return RedirectResponse(_sku_ml_url(return_sku_ml, str(error)), status_code=303)
        return RedirectResponse("/configuracion/plantilla", status_code=303)

    with get_connection(settings.database_path) as connection:
        connection.execute(
            "INSERT INTO walmart_templates (original_name, stored_name) VALUES (?, ?)",
            (file.filename or "plantilla-walmart.xlsx", stored_name),
        )
        connection.commit()
    if return_sku_ml:
        return RedirectResponse(
            _sku_ml_url(
                return_sku_ml,
                "Plantilla Vestuario actualizada. Se limpiará antes de cada generación.",
            ),
            status_code=303,
        )
    return RedirectResponse(
        "/configuracion/plantilla?message="
        + quote("Plantilla Vestuario actualizada. Se limpiará antes de cada generación."),
        status_code=303,
    )


@app.post("/mercado-libre/sku-ml/{sku_ml}/generate")
def generate_mercado_libre_template(
    sku_ml: str,
    source_group: str = Form("mercado-libre-ripholia-15"),
    template_id: int = Form(...),
    product_name: str = Form(...),
    ean_codes: str = Form(...),
    condition: str = Form("Nuevo"),
    photo_url: str = Form(""),
    description: str = Form(""),
    fabric_design: str = Form("Lisa"),
    shipping_cost: str = Form(""),
    pickup: str = Form(""),
    warranty_type: str = Form("Garantía del vendedor"),
    warranty_time: str = Form("6"),
    warranty_unit: str = Form("meses"),
    manufacturer: str = Form("Ripholia"),
    model: str = Form(""),
    gender: str = Form("Mujer"),
    brand: str = Form(""),
    color: str = Form(""),
    neck_type: str = Form("Redondo"),
    material: str = Form(""),
    composition: str = Form(""),
    personalized: str = Form("No"),
    stock: int = Form(1),
    price: str = Form(""),
    currency: str = Form("$"),
    listing_type: str = Form("Clásica"),
    shipping_method: str = Form("Mercado Envíos"),
    settings: Settings = Depends(app_settings),
):
    try:
        product, _ = _get_source_product(settings, sku_ml, source_group)
    except HTTPException as error:
        return RedirectResponse(
            _sku_ml_url(sku_ml, str(error.detail), source_group), status_code=303
        )

    codes = [line.strip() for line in ean_codes.splitlines() if line.strip()]
    if len(codes) != len(product.variants):
        return RedirectResponse(
            _sku_ml_url(
                sku_ml,
                f"Debes ingresar un código universal por cada variante ({len(product.variants)}).",
                source_group,
            ),
            status_code=303,
        )
    if len(set(codes)) != len(codes) or any(not validate_ean13(code) for code in codes):
        return RedirectResponse(
            _sku_ml_url(sku_ml, "Los códigos deben ser EAN-13 válidos y únicos.", source_group),
            status_code=303,
        )

    option_fields = {
        "Condición": (condition, MERCADO_LIBRE_OPTIONS["condition"]),
        "Diseño de la tela": (fabric_design, MERCADO_LIBRE_OPTIONS["fabric_design"]),
        "Moneda": (currency, MERCADO_LIBRE_OPTIONS["currency"]),
        "Tipo de publicación": (listing_type, MERCADO_LIBRE_OPTIONS["listing_type"]),
        "Forma de envío": (shipping_method, MERCADO_LIBRE_OPTIONS["shipping_method"]),
        "Costo de envío": (shipping_cost, MERCADO_LIBRE_OPTIONS["shipping_cost"]),
        "Retiro en persona": (pickup, MERCADO_LIBRE_OPTIONS["pickup"]),
        "Tipo de garantía": (warranty_type, MERCADO_LIBRE_OPTIONS["warranty_type"]),
        "Unidad de garantía": (warranty_unit, MERCADO_LIBRE_OPTIONS["warranty_unit"]),
        "Género": (gender, MERCADO_LIBRE_OPTIONS["gender"]),
        "Color": (color, MERCADO_LIBRE_OPTIONS["colors"]),
        "Tipo de cuello": (neck_type, MERCADO_LIBRE_OPTIONS["neck_type"]),
        "Material principal": (material, MERCADO_LIBRE_OPTIONS["material"]),
        "Personalizado": (personalized, MERCADO_LIBRE_OPTIONS["personalized"]),
    }
    invalid_options = [
        label for label, (value, options) in option_fields.items()
        if value.strip() not in options
    ]
    if invalid_options:
        return RedirectResponse(
            _sku_ml_url(
                sku_ml,
                f"Opción no válida en: {', '.join(invalid_options)}.",
                source_group,
            ),
            status_code=303,
        )

    values = {
        "Título": product_name,
        "Fotos": photo_url,
        "Descripción": description,
        "Color": color,
        "Costo de envío": shipping_cost,
        "Retiro en persona": pickup,
        "Fabricante": manufacturer,
        "Modelo": model or product.sku_base,
        "Género": gender,
        "Marca": brand or product.brand,
        "Material principal": material,
        "Composición": composition,
        "Precio": price or str(product.price),
    }
    missing = [label for label, value in values.items() if not str(value).strip()]
    if missing:
        return RedirectResponse(
            _sku_ml_url(sku_ml, f"Falta completar: {', '.join(missing)}.", source_group),
            status_code=303,
        )
    try:
        numeric_price = Decimal(str(values["Precio"]).replace(",", "."))
    except InvalidOperation:
        return RedirectResponse(
            _sku_ml_url(sku_ml, "El precio no es válido.", source_group), status_code=303
        )

    with get_connection(settings.database_path) as connection:
        template = connection.execute(
            "SELECT original_name, stored_name FROM walmart_templates "
            "WHERE id = ? AND category = 'MercadoLibre-UniformesMedicos'",
            (template_id,),
        ).fetchone()
        if template is None:
            return RedirectResponse(
                _sku_ml_url(sku_ml, "La plantilla de Mercado Libre no está disponible.", source_group),
                status_code=303,
            )
        source_path = settings.uploads_dir / Path(template["stored_name"]).name
        if not source_path.is_file():
            return RedirectResponse(
                _sku_ml_url(sku_ml, "No se encontró la plantilla cargada.", source_group),
                status_code=303,
            )
        stored_name = f"{uuid4().hex}.xlsx"
        output_path = settings.uploads_dir / stored_name
        try:
            create_filled_product_template(
                source_path,
                output_path,
                rows=_build_mercado_libre_rows(
                    product,
                    product_name=product_name.strip(),
                    ean_codes=codes,
                    condition=condition.strip(),
                    photo_url=photo_url.strip(),
                    description=description.strip(),
                    listing_type=listing_type.strip(),
                    currency=currency.strip(),
                    shipping_method=shipping_method.strip(),
                    shipping_cost=shipping_cost.strip(),
                    pickup=pickup.strip(),
                    warranty_type=warranty_type.strip(),
                    warranty_time=warranty_time.strip(),
                    warranty_unit=warranty_unit.strip(),
                    manufacturer=manufacturer.strip(),
                    model=(model.strip() or product.sku_base),
                    gender=gender.strip(),
                    brand=(brand.strip() or product.brand),
                    color=color.strip(),
                    fabric_design=fabric_design.strip(),
                    neck_type=neck_type.strip(),
                    material=material.strip(),
                    composition=composition.strip(),
                    personalized=personalized.strip(),
                    stock=stock,
                    price=numeric_price,
                ),
                sheet_name="Uniformes para Médicos",
                data_start_row=7,
                preserve_formula_columns={"B", "O", "AD", "AE"},
            )
        except TemplateProcessingError as error:
            return RedirectResponse(
                _sku_ml_url(sku_ml, str(error), source_group), status_code=303
            )
        display_name = f"{product.sku_base}-mercado-libre.xlsx"
        connection.execute(
            "INSERT INTO product_outputs (sku_base, original_name, stored_name) VALUES (?, ?, ?)",
            (product.sku_base, display_name, stored_name),
        )
        connection.commit()
    return RedirectResponse(
        _sku_ml_url(sku_ml, "Planilla de Mercado Libre generada correctamente.", source_group),
        status_code=303,
    )


@app.get("/mercado-libre/configuracion/plantilla", response_class=HTMLResponse)
def mercado_libre_template_settings(
    request: Request,
    message: str | None = None,
    settings: Settings = Depends(app_settings),
):
    with get_connection(settings.database_path) as connection:
        template = connection.execute(
            "SELECT original_name, uploaded_at FROM walmart_templates "
            "WHERE category = 'MercadoLibre-UniformesMedicos' "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return templates.TemplateResponse(
        request,
        "mercado_libre_template_settings.html",
        {"template": template, "message": message},
    )


@app.post("/mercado-libre-templates")
async def upload_mercado_libre_template(
    file: UploadFile = File(...),
    settings: Settings = Depends(app_settings),
):
    try:
        stored_name = await save_upload(
            file,
            settings.uploads_dir,
            max_bytes=settings.max_upload_mb * 1024 * 1024,
        )
    except ValueError as error:
        return RedirectResponse(
            "/mercado-libre/configuracion/plantilla?message=" + quote(str(error)),
            status_code=303,
        )

    with get_connection(settings.database_path) as connection:
        connection.execute(
            "INSERT INTO walmart_templates (category, original_name, stored_name) "
            "VALUES (?, ?, ?)",
            (
                "MercadoLibre-UniformesMedicos",
                file.filename or "plantilla-mercado-libre.xlsx",
                stored_name,
            ),
        )
        connection.commit()
    return RedirectResponse(
        "/mercado-libre/configuracion/plantilla?message="
        + quote("Plantilla de Mercado Libre actualizada."),
        status_code=303,
    )


@app.post("/sku-ml/{sku_ml}/generate")
def generate_product_template(
    sku_ml: str,
    source_group: str = Form("ripholia-duplicados-35"),
    template_id: int = Form(...),
    product_name: str = Form(...),
    image_sheet_sku: str = Form(...),
    image_sheet_url: str = Form(""),
    main_image_url: str = Form(""),
    image_2_url: str = Form(""),
    image_3_url: str = Form(""),
    number_of_codes: int = Form(...),
    ean_codes: str = Form(...),
    long_description: str = Form(...),
    short_description: str = Form(...),
    warranty_text: str = Form(...),
    warranty_condition: str = Form(...),
    gender: str = Form(...),
    color: str = Form(...),
    model: str = Form(...),
    variant_group_id: str = Form(...),
    material: str = Form(...),
    features: str = Form(...),
    keywords: str = Form(...),
    brand: str = Form(""),
    price: str = Form(""),
    height_cm: str = Form(""),
    width_cm: str = Form(""),
    depth_cm: str = Form(""),
    shipping_weight_kg: str = Form(""),
    variant_size: str = Form(""),
    settings: Settings = Depends(app_settings),
):
    def detail_url(message: str | None = None) -> str:
        return _sku_ml_url(sku_ml, message, source_group)

    product, selected_variant = _get_source_product(settings, sku_ml, source_group)
    editable_values = {
        "Marca": brand.strip() or product.brand,
        "Precio": price.strip() or str(product.price),
        "Alto": height_cm.strip() or str(product.height_cm),
        "Ancho": width_cm.strip() or str(product.width_cm),
        "Profundidad": depth_cm.strip() or str(product.depth_cm),
        "Peso de envío": shipping_weight_kg.strip() or str(product.shipping_weight_kg),
    }
    try:
        numeric_values = {
            key: Decimal(value.replace(",", "."))
            for key, value in editable_values.items()
            if key != "Marca"
        }
    except InvalidOperation as error:
        return RedirectResponse(detail_url("Los datos numéricos del producto no son válidos."), status_code=303)
    entered_image_urls = (main_image_url.strip(), image_2_url.strip(), image_3_url.strip())
    if all(entered_image_urls):
        image_urls = ProductImageUrls(
            sku_parent=image_sheet_sku.strip(),
            main=entered_image_urls[0],
            secondary=entered_image_urls[1],
            secondary_1=entered_image_urls[2],
        )
    else:
        try:
            image_urls = fetch_image_urls(
                image_sheet_url.strip() or settings.image_sheet_csv_url,
                image_sheet_sku,
            )
        except ImageUrlsError as error:
            return RedirectResponse(detail_url(str(error)), status_code=303)

    entered_values = {
        "Nombre del producto": product_name,
        "Talla": variant_size.strip() or selected_variant.size,
        "Marca": editable_values["Marca"],
        "Precio": editable_values["Precio"],
        "Alto": editable_values["Alto"],
        "Ancho": editable_values["Ancho"],
        "Profundidad": editable_values["Profundidad"],
        "Peso de envío": editable_values["Peso de envío"],
        "Descripción larga": long_description,
        "Descripción corta": short_description,
        "Texto de garantía": warranty_text,
        "Condiciones de garantía": warranty_condition,
        "Género": gender,
        "Color": color,
        "Modelo": model,
        "ID de grupo variante": variant_group_id,
        "Material": material,
        "Características": features,
        "Palabras clave": keywords,
    }
    missing = [label for label, value in entered_values.items() if not value.strip()]
    if missing:
        return RedirectResponse(
            detail_url(f"Falta completar: {', '.join(missing)}."),
            status_code=303,
        )

    codes = [line.strip() for line in ean_codes.splitlines() if line.strip()]
    if number_of_codes != len(product.variants):
        return RedirectResponse(
            detail_url(
                f"La cantidad de EAN se calcula automáticamente: este SKU padre tiene {len(product.variants)} SKU hijos.",
            ),
            status_code=303,
        )
    if number_of_codes != len(codes):
        return RedirectResponse(
            detail_url(
                f"number_of_codes indica {number_of_codes}, pero se recibieron {len(codes)} códigos.",
            ),
            status_code=303,
        )
    if len(codes) != len(product.variants):
        return RedirectResponse(
            detail_url(
                f"Debes pegar {len(product.variants)} códigos EAN, uno por cada variante.",
            ),
            status_code=303,
        )
    if len(set(codes)) != len(codes) or any(not validate_ean13(code) for code in codes):
        return RedirectResponse(
            detail_url("Los códigos deben ser EAN-13 válidos y únicos."),
            status_code=303,
        )
    image_url_values = (image_urls.main, image_urls.secondary, image_urls.secondary_1)
    if any(not value.lower().startswith(("https://", "http://")) for value in image_url_values):
        return RedirectResponse(
            detail_url("Las tres imágenes deben tener una URL que comience con http:// o https://."),
            status_code=303,
        )

    with get_connection(settings.database_path) as connection:
        template = connection.execute(
            "SELECT id, original_name, stored_name FROM walmart_templates WHERE id = ?",
            (template_id,),
        ).fetchone()
        if template is None:
            return RedirectResponse(
                detail_url("La plantilla seleccionada ya no está disponible."),
                status_code=303,
            )

        source_path = settings.uploads_dir / Path(template["stored_name"]).name
        if not source_path.is_file():
            return RedirectResponse(
                detail_url("No se encontró el archivo de plantilla. Vuelve a cargarlo."),
                status_code=303,
            )

        display_name = f"{product.sku_base}-walmart.xlsx"
        stored_name = f"{uuid4().hex}.xlsx"
        output_path = settings.uploads_dir / stored_name
        try:
            create_filled_product_template(
                source_path,
                output_path,
                rows=_build_product_rows(
                    product,
                    product_name=product_name.strip(),
                    ean_codes=codes,
                    main_image_url=image_urls.main,
                    image_2_url=image_urls.secondary,
                    image_3_url=image_urls.secondary_1,
                    long_description=long_description.strip(),
                    short_description=short_description.strip(),
                    warranty_text=warranty_text.strip(),
                    warranty_condition=warranty_condition.strip(),
                    gender=gender.strip(),
                    color=color.strip(),
                    model=model.strip(),
                    variant_group_id=variant_group_id.strip(),
                    material=material.strip(),
                    features=features.strip(),
                    keywords=keywords.strip(),
                    brand=editable_values["Marca"],
                    price=numeric_values["Precio"],
                    height_cm=numeric_values["Alto"],
                    width_cm=numeric_values["Ancho"],
                    depth_cm=numeric_values["Profundidad"],
                    shipping_weight_kg=numeric_values["Peso de envío"],
                    selected_variant_sku=selected_variant.sku,
                    selected_variant_size=variant_size.strip() or selected_variant.size,
                ),
            )
        except TemplateProcessingError as error:
            return RedirectResponse(detail_url(str(error)), status_code=303)

        connection.execute(
            "INSERT INTO product_outputs (sku_base, original_name, stored_name) VALUES (?, ?, ?)",
            (product.sku_base, display_name, stored_name),
        )
        connection.commit()
    return RedirectResponse(
        detail_url("Planilla completada y lista para descargar."),
        status_code=303,
    )


@app.get("/configuracion/plantilla", response_class=HTMLResponse)
def template_settings(
    request: Request,
    message: str | None = None,
    settings: Settings = Depends(app_settings),
):
    with get_connection(settings.database_path) as connection:
        template = connection.execute(
            "SELECT original_name, uploaded_at FROM walmart_templates "
            "WHERE category = 'Vestuario' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return templates.TemplateResponse(
        request,
        "template_settings.html",
        {"template": template, "message": message},
    )


@app.get("/product-outputs/{output_id}/download")
def download_product_output(output_id: int, settings: Settings = Depends(app_settings)):
    with get_connection(settings.database_path) as connection:
        output = connection.execute(
            "SELECT original_name, stored_name FROM product_outputs WHERE id = ?", (output_id,)
        ).fetchone()
    if output is None:
        raise HTTPException(status_code=404, detail="No se encontró la planilla")
    file_path = settings.uploads_dir / Path(output["stored_name"]).name
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="El archivo ya no está disponible")
    return FileResponse(
        file_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=output["original_name"],
    )


@app.post("/campaigns")
def add_campaign(
    name: str = Form(...),
    brand: str = Form(...),
    discount: str = Form(...),
    settings: Settings = Depends(app_settings),
):
    if not all(value.strip() for value in (name, brand, discount)):
        raise HTTPException(status_code=400, detail="Completa todos los campos de la campaña")
    with get_connection(settings.database_path) as connection:
        campaign = create_campaign(
            connection, name=name, brand=brand, discount=discount
        )
    return RedirectResponse(url=f"/campaigns/{campaign.id}", status_code=303)


@app.get("/campaigns/{campaign_id}", response_class=HTMLResponse)
def campaign_detail(
    campaign_id: int, request: Request, settings: Settings = Depends(app_settings)
):
    with get_connection(settings.database_path) as connection:
        try:
            campaign = get_campaign(connection, campaign_id)
            documents = connection.execute(
                "SELECT id, document_type, original_name, stored_name, uploaded_at "
                "FROM documents WHERE campaign_id = ? ORDER BY id DESC",
                (campaign_id,),
            ).fetchall()
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
    return templates.TemplateResponse(
        request,
        "campaign.html",
        {
            "campaign": campaign,
            "documents": documents,
            "has_walmart_template": any(
                document["document_type"] == "Plantilla Walmart"
                for document in documents
            ),
            "statuses": VALID_STATUSES,
        },
    )


@app.post("/campaigns/{campaign_id}/documents")
async def upload_document(
    campaign_id: int,
    document_type: str = Form(...),
    file: UploadFile = File(...),
    settings: Settings = Depends(app_settings),
):
    if document_type not in UPLOAD_DOCUMENT_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de documento no válido")
    with get_connection(settings.database_path) as connection:
        try:
            get_campaign(connection, campaign_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

        try:
            stored_name = await save_upload(
                file,
                settings.uploads_dir,
                max_bytes=settings.max_upload_mb * 1024 * 1024,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

        connection.execute(
            "INSERT INTO documents (campaign_id, document_type, original_name, stored_name) "
            "VALUES (?, ?, ?, ?)",
            (campaign_id, document_type, file.filename or "sin_nombre.xlsx", stored_name),
        )
        connection.commit()
    return RedirectResponse(url=f"/campaigns/{campaign_id}", status_code=303)


@app.post("/campaigns/{campaign_id}/clean-template")
def create_clean_campaign_template(
    campaign_id: int, settings: Settings = Depends(app_settings)
):
    """Genera una copia de la última plantilla Walmart sin filas de productos."""
    with get_connection(settings.database_path) as connection:
        try:
            get_campaign(connection, campaign_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

        template = connection.execute(
            "SELECT original_name, stored_name FROM documents "
            "WHERE campaign_id = ? AND document_type = ? "
            "ORDER BY id DESC LIMIT 1",
            (campaign_id, "Plantilla Walmart"),
        ).fetchone()
        if template is None:
            raise HTTPException(status_code=400, detail="Primero adjunta una plantilla Walmart")

        source_path = settings.uploads_dir / Path(template["stored_name"]).name
        original_stem = Path(template["original_name"]).stem
        display_name = f"{original_stem}-plantilla-limpia.xlsx"
        stored_name = f"{uuid4().hex}.xlsx"
        output_path = settings.uploads_dir / stored_name

        try:
            create_clean_template(source_path, output_path)
        except TemplateProcessingError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

        connection.execute(
            "INSERT INTO documents (campaign_id, document_type, original_name, stored_name) "
            "VALUES (?, ?, ?, ?)",
            (campaign_id, GENERATED_DOCUMENT_TYPE, display_name, stored_name),
        )
        connection.commit()
    return RedirectResponse(url=f"/campaigns/{campaign_id}", status_code=303)


@app.get("/documents/{document_id}/download")
def download_document(document_id: int, settings: Settings = Depends(app_settings)):
    with get_connection(settings.database_path) as connection:
        document = connection.execute(
            "SELECT original_name, stored_name FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
    if document is None:
        raise HTTPException(status_code=404, detail="No se encontró el documento")

    file_path = settings.uploads_dir / Path(document["stored_name"]).name
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="El archivo ya no está disponible")
    return FileResponse(
        file_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=document["original_name"],
    )


@app.post("/campaigns/{campaign_id}/status")
def change_campaign_status(
    campaign_id: int,
    status: str = Form(...),
    settings: Settings = Depends(app_settings),
):
    with get_connection(settings.database_path) as connection:
        try:
            update_status(connection, campaign_id=campaign_id, status=status)
        except (LookupError, ValueError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    return RedirectResponse(url=f"/campaigns/{campaign_id}", status_code=303)
