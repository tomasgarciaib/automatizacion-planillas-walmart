import io

from openpyxl import Workbook

from app.services.image_urls import fetch_image_urls


class _FakeResponse(io.BytesIO):
    def __init__(self, content: bytes):
        super().__init__(content)
        self.headers = {"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def test_fetch_image_urls_reads_xlsx(monkeypatch):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["SKU", "URL JPG 1", "URL JPG 2", "URL JPG 3"])
    sheet.append(["400-2", "https://example.com/1.jpg", "https://example.com/2.jpg", "https://example.com/3.jpg"])
    output = io.BytesIO()
    workbook.save(output)

    monkeypatch.setattr(
        "app.services.image_urls.urlopen",
        lambda *_args, **_kwargs: _FakeResponse(output.getvalue()),
    )

    result = fetch_image_urls("https://example.com/imagenes.xlsx", "400-2")

    assert result.sku_parent == "400-2"
    assert result.main == "https://example.com/1.jpg"
    assert result.secondary == "https://example.com/2.jpg"
    assert result.secondary_1 == "https://example.com/3.jpg"
