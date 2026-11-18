from decimal import Decimal

from app.main import _build_mercado_libre_rows
from app.services.mercado_libre import fetch_mercado_libre_items
from app.services.source_products import ProductVariant, SourceProduct


class _FakeResponse:
    def __init__(self, content: str):
        self.content = content.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.content


def test_fetch_mercado_libre_items_maps_tracking_sheet(monkeypatch):
    csv_content = (
        "Responsable,Estados: SKU,Subida correctamente SKU Crazy Family,"
        "Pendiente SKU Abizi,Subida con errores SKU Ofertas Imperdibles,"
        "No existe SKU Moisés,Avance,PRECIO,TODAS SUBIDAS,Nota\n"
        "Jeremi,RIP-101-1,SUBIDA CORRECTAMENTE,PENDIENTE,SUBIDA CON ERRORES,"
        "NO EXISTE,2 de 4,SUBIDA CORRECTAMENTE,PENDIENTE,Revisar precio\n"
    )
    monkeypatch.setattr(
        "app.services.mercado_libre.urlopen",
        lambda *_args, **_kwargs: _FakeResponse(csv_content),
    )

    items = fetch_mercado_libre_items("https://example.test/sheet.csv")

    assert len(items) == 1
    assert items[0].sku == "RIP-101-1"
    assert items[0].responsible == "Jeremi"
    assert items[0].moises_status == "NO EXISTE"
    assert items[0].advance == "2 de 4"
    assert items[0].note == "Revisar precio"


def test_build_mercado_libre_rows_uses_template_columns():
    product = SourceProduct(
        sku_base="L-101-1",
        description="Delantal de prueba",
        brand="Ripholia",
        responsible="Jeremi",
        drive_status="Producto subido",
        price=Decimal("34790"),
        height_cm=Decimal("2"),
        width_cm=Decimal("23"),
        depth_cm=Decimal("33"),
        shipping_weight_kg=Decimal("0.254"),
        variants=(ProductVariant("L-RIP-101-1-XS", "XS"),),
    )

    rows = _build_mercado_libre_rows(
        product,
        product_name="Delantal Mujer Ripholia",
        ean_codes=["1234567890128"],
        condition="Nuevo",
        photo_url="https://example.com/image.jpg",
        description="Descripción de prueba",
        listing_type="Clásica",
        currency="$",
        shipping_method="Mercado Envíos",
        shipping_cost="Ofreces envío gratis",
        pickup="No acepto",
        warranty_type="Garantía del vendedor",
        warranty_time="6",
        warranty_unit="meses",
        manufacturer="Ripholia",
        model="L-101-1",
        gender="Mujer",
        brand="Ripholia",
        color="Azul marino",
        fabric_design="Lisa",
        neck_type="Redondo",
        material="Poliéster",
        composition="100% Poliéster",
        personalized="No",
        stock=1,
        price=Decimal("34790"),
    )

    assert rows == [
        {
            "A": "Delantal Mujer Ripholia",
            "C": "Nuevo",
            "D": "1234567890128",
            "E": "Azul marino",
            "F": "Lisa",
            "G": "XS",
            "H": "https://example.com/image.jpg",
            "I": "L-RIP-101-1-XS",
            "J": 1,
            "K": Decimal("34790"),
            "L": "$",
            "M": "Descripción de prueba",
            "N": "Clásica",
            "P": "Mercado Envíos",
            "Q": "Ofreces envío gratis",
            "R": "No acepto",
            "S": "Garantía del vendedor",
            "T": "6",
            "U": "meses",
            "V": "Ripholia",
            "W": "L-101-1",
            "X": "Mujer",
            "Y": "Ripholia",
            "Z": "Redondo",
            "AA": "Poliéster",
            "AB": "100% Poliéster",
            "AC": "No",
        }
    ]

