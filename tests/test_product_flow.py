import io
import zipfile
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from app.database import get_connection, initialize_database
from app.main import _format_walmart_parent_sku, app, app_settings
from app.services.ean import generate_ean13_massive
from app.services.image_urls import ProductImageUrls
from app.services.source_products import ProductVariant, SourceProduct
from app.settings import Settings


def _write_template(path: Path) -> None:
    workbook_xml = """<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\"><sheets><sheet name=\"Hidden_clothing_other\" sheetId=\"1\" state=\"hidden\" r:id=\"rId1\"/><sheet name=\"Vestuario\" sheetId=\"2\" r:id=\"rId2\"/></sheets></workbook>"""
    relationships_xml = """<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Target=\"worksheets/sheet1.xml\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\"/><Relationship Id=\"rId2\" Target=\"worksheets/sheet2.xml\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\"/></Relationships>"""
    hidden_sheet = """<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData/></worksheet>"""
    product_sheet = """<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\"><sheetData><row r=\"9\"><c r=\"D9\" t=\"inlineStr\"><is><t>SKU</t></is></c></row></sheetData></worksheet>"""
    with zipfile.ZipFile(path, "w") as workbook:
        workbook.writestr("xl/workbook.xml", workbook_xml)
        workbook.writestr("xl/_rels/workbook.xml.rels", relationships_xml)
        workbook.writestr("xl/worksheets/sheet1.xml", hidden_sheet)
        workbook.writestr("xl/worksheets/sheet2.xml", product_sheet)


def _product() -> SourceProduct:
    return SourceProduct(
        sku_base="L-569-14",
        description="Pantalón Jogger clínico PRIVE. - Verde Esmeralda",
        brand="Ripholia",
        responsible="Tomas",
        drive_status="",
        price=Decimal("31790"),
        height_cm=Decimal("4"),
        width_cm=Decimal("23"),
        depth_cm=Decimal("30"),
        shipping_weight_kg=Decimal("0.296"),
        variants=(
            ProductVariant("L-RIP-569-14-XS", "XS"),
            ProductVariant("L-RIP-569-14-S", "S"),
        ),
    )


def test_product_flow_creates_downloadable_walmart_file(tmp_path: Path, monkeypatch):
    settings = Settings(data_dir=tmp_path / "data")
    initialize_database(settings.database_path)
    source_template = tmp_path / "vestuario.xlsx"
    _write_template(source_template)
    product = _product()
    monkeypatch.setattr("app.main.fetch_products", lambda _url: [product])
    monkeypatch.setattr(
        "app.main.fetch_image_urls",
        lambda _url, sku: ProductImageUrls(
            sku_parent=sku,
            main="https://example.com/imagen-1.jpg",
            secondary="https://example.com/imagen-2.jpg",
            secondary_1="https://example.com/imagen-3.jpg",
        ),
    )
    app.dependency_overrides[app_settings] = lambda: settings
    client = TestClient(app)
    try:
        detail = client.get("/sku-ml/L-RIP-569-14-XS")
        assert detail.status_code == 200
        assert "Pantalón Jogger" in detail.text
        assert detail.text.count('data-sku="L-RIP-569-14-XS"') == 1
        assert detail.text.count('data-sku="L-RIP-569-14-S"') == 1
        assert detail.text.count('class="modal fade sku-modal"') == 2
        assert detail.text.count('data-modal-target="sku-modal-') == 2

        alpargatas_detail = client.get(
            "/sku-ml/L-RIP-569-14-XS?source_group=alpargatas-15"
        )
        assert alpargatas_detail.status_code == 200
        assert "Garant\u00eda legal por fallas de fabricaci\u00f3n" in alpargatas_detail.text

        with source_template.open("rb") as file:
            upload = client.post(
                "/walmart-templates",
                data={"return_sku_ml": "L-RIP-569-14-XS"},
                files={"file": ("vestuario.xlsx", file, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                follow_redirects=False,
            )
        assert upload.status_code == 303

        detail_with_template = client.get("/sku-ml/L-RIP-569-14-XS")
        assert detail_with_template.text.count('data-sku="L-RIP-569-14-XS"') == 1
        assert detail_with_template.text.count('data-sku="L-RIP-569-14-S"') == 1
        assert detail_with_template.text.count('class="modal fade sku-modal"') == 2
        assert detail_with_template.text.count('data-modal-target="sku-modal-') == 2

        generated = client.post(
            "/sku-ml/L-RIP-569-14-XS/generate",
            data={
                "template_id": "1",
                "product_name": "Nombre modificado por el usuario",
                "image_sheet_sku": "569-14",
                "main_image_url": "https://custom.example.com/main.jpg",
                "image_2_url": "https://custom.example.com/second.jpg",
                "image_3_url": "https://custom.example.com/third.jpg",
                "number_of_codes": "2",
                "ean_codes": "\n".join(generate_ean13_massive(2, unique=True)),
                "long_description": "Descripción larga de prueba.",
                "short_description": "Descripción corta.",
                "warranty_text": "Garantía del vendedor.",
                "warranty_condition": "Condiciones de garantía de prueba.",
                "gender": "Mujer",
                "color": "Verde Esmeralda",
                "model": "MODELO-CUSTOM",
                "variant_group_id": "GRUPO-CUSTOM",
                "material": "Poliéster.",
                "features": "Uso clínico.",
                "keywords": "pantalón, clínico",
            },
            follow_redirects=False,
        )
        assert generated.status_code == 303

        with get_connection(settings.database_path) as connection:
            output = connection.execute("SELECT id FROM product_outputs").fetchone()
        assert output is not None
        download = client.get(f"/product-outputs/{output['id']}/download")
        assert download.status_code == 200
        assert download.content[:2] == b"PK"
        with zipfile.ZipFile(io.BytesIO(download.content)) as workbook:
            sheet = workbook.read("xl/worksheets/sheet2.xml")
        assert b"Nombre modificado por el usuario" in sheet
        assert b"MODELO-CUSTOM" in sheet
        assert b"GRUPO-CUSTOM" in sheet
        assert b"custom.example.com/main.jpg" in sheet
        assert b"Condiciones de garant" in sheet
    finally:
        client.close()
        app.dependency_overrides.clear()


def test_walmart_parent_sku_adds_rip_without_duplicating_it():
    assert _format_walmart_parent_sku("L-400-2") == "L-RIP-400-2"
    assert _format_walmart_parent_sku("L-RIP-400-2") == "L-RIP-400-2"


def test_walmart_parent_sku_keeps_alpargatas_sku_from_excel():
    assert _format_walmart_parent_sku("A-400-2", add_rip=False) == "A-400-2"


def test_ripholia_uses_modal_form_and_keeps_rip_in_parent_sku(tmp_path: Path, monkeypatch):
    settings = Settings(data_dir=tmp_path / "data")
    initialize_database(settings.database_path)
    product = _product()
    monkeypatch.setattr("app.main.fetch_products", lambda _url: [product])
    monkeypatch.setattr(
        "app.main.fetch_image_urls",
        lambda _url, sku: ProductImageUrls(
            sku_parent=sku,
            main="https://example.com/imagen-1.jpg",
            secondary="https://example.com/imagen-2.jpg",
            secondary_1="https://example.com/imagen-3.jpg",
        ),
    )
    app.dependency_overrides[app_settings] = lambda: settings
    client = TestClient(app)
    try:
        detail = client.get(
            "/sku-ml/L-RIP-569-14-XS?source_group=ripholia-15"
        )
        assert detail.status_code == 200
        assert "SKU padre en Walmart:</strong> L-RIP-569-14" in detail.text
        assert detail.text.count('class="modal fade sku-modal"') == 2
        assert detail.text.count('id="product-form-template"') == 1
        assert 'Datos generados con IA' in detail.text
        assert 'name="source_group" value="ripholia-15"' in detail.text
    finally:
        client.close()
        app.dependency_overrides.clear()
