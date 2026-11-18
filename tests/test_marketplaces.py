from decimal import Decimal

from fastapi.testclient import TestClient

from app.main import app, app_settings
from app.services.source_products import ProductVariant, SourceProduct
from app.settings import Settings
from app.services.mercado_libre import MercadoLibreItem


def _product_without_responsible() -> SourceProduct:
    return SourceProduct(
        sku_base="L-569-14",
        description="Pantalón Jogger clínico PRIVE.",
        brand="Ripholia",
        responsible="",
        drive_status="",
        price=Decimal("31790"),
        height_cm=Decimal("4"),
        width_cm=Decimal("23"),
        depth_cm=Decimal("30"),
        shipping_weight_kg=Decimal("0.296"),
        variants=(ProductVariant("L-RIP-569-14-XS", "XS"),),
    )


def test_home_shows_marketplace_buttons():
    client = TestClient(app)
    try:
        response = client.get("/")
        assert response.status_code == 200
        for marketplace in ("Walmart", "Falabella", "Sencosud", "Mercado Libre"):
            assert marketplace in response.text
        assert 'href="/walmart"' in response.text
        assert 'href="/mercado-libre"' in response.text
    finally:
        client.close()


def test_walmart_shows_unassigned_skus(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    monkeypatch.setattr("app.main.fetch_products", lambda _url: [_product_without_responsible()])
    app.dependency_overrides[app_settings] = lambda: settings
    client = TestClient(app)
    try:
        response = client.get("/walmart")
        assert response.status_code == 200
        assert "1 SKU ML" in response.text
        assert "SKU ML sin asignar" in response.text
        assert 'href="/walmart/alpargatas-15"' in response.text
        assert "Alpargatas 15" in response.text
    finally:
        client.close()
        app.dependency_overrides.clear()


def test_mercado_libre_marketplace_is_enabled(monkeypatch):
    monkeypatch.setattr(
        "app.main.fetch_mercado_libre_items",
        lambda _url: [
            MercadoLibreItem(
                sku="RIP-101-1",
                responsible="Jeremi",
                crazy_status="SUBIDA CORRECTAMENTE",
                abizi_status="PENDIENTE",
                ofertas_status="SUBIDA CORRECTAMENTE",
                moises_status="SUBIDA CORRECTAMENTE",
                advance="3 de 4",
                price_status="SUBIDA CORRECTAMENTE",
                all_uploaded_status="PENDIENTE",
            )
        ],
    )
    client = TestClient(app)
    try:
        groups = client.get("/mercado-libre")
        products = client.get("/mercado-libre/ripholia-competitivos-15")
        assert groups.status_code == 200
        assert 'href="/mercado-libre/ripholia-competitivos-15"' in groups.text
        assert products.status_code == 200
        assert "RIP-101-1" in products.text
    finally:
        client.close()


def test_mercado_libre_links_to_walmart_product_form(monkeypatch):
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
    monkeypatch.setattr("app.main.fetch_products", lambda _url: [product])
    monkeypatch.setattr(
        "app.main.fetch_mercado_libre_items",
        lambda _url: [
            MercadoLibreItem(
                sku="RIP-101-1",
                responsible="Jeremi",
                crazy_status="SUBIDA CORRECTAMENTE",
                abizi_status="SUBIDA CORRECTAMENTE",
                ofertas_status="SUBIDA CORRECTAMENTE",
                moises_status="SUBIDA CORRECTAMENTE",
                advance="4 de 4",
                price_status="SUBIDA CORRECTAMENTE",
                all_uploaded_status="SUBIDA CORRECTAMENTE",
            )
        ],
    )
    client = TestClient(app)
    try:
        response = client.get("/mercado-libre/ripholia-competitivos-15")
        assert response.status_code == 200
        assert "L-101-1" in response.text
        assert "/sku-ml/L-RIP-101-1-XS" in response.text
        assert "Crear plantilla" in response.text
    finally:
        client.close()
