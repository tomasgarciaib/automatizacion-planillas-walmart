from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuración de la aplicación por variables de entorno."""

    app_env: str = "development"
    data_dir: Path = Path("data")
    max_upload_mb: int = 25
    source_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1DAICEPsph-ORFQquheCFOlLSjMUgwyqN/gviz/tq?"
        "tqx=out:csv&gid=1469600269"
    )
    source_sheet_web_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1DAICEPsph-ORFQquheCFOlLSjMUgwyqN/edit?"
        "gid=1469600269#gid=1469600269"
    )
    ripholia_15_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "169GsmKhYKrF5UPOhLxEj1gX_Vt_Jl3p2/gviz/tq?"
        "tqx=out:csv&gid=1843448798"
    )
    ripholia_15_sheet_web_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "169GsmKhYKrF5UPOhLxEj1gX_Vt_Jl3p2/edit?"
        "gid=1843448798#gid=1843448798"
    )
    alpargatas_15_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1T8Vh8JyDxNrcUjseDuF7m5sOX8T-oTlS/gviz/tq?"
        "tqx=out:csv&gid=889235252"
    )
    alpargatas_15_sheet_web_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1T8Vh8JyDxNrcUjseDuF7m5sOX8T-oTlS/edit?"
        "gid=889235252#gid=889235252"
    )
    albalux_15_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "16_H8fA-arCD_Btcziu9Bn6vBhcxJPV5Z/gviz/tq?"
        "tqx=out:csv&gid=357721768"
    )
    albalux_15_sheet_web_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "16_H8fA-arCD_Btcziu9Bn6vBhcxJPV5Z/edit?"
        "gid=357721768#gid=357721768"
    )
    albalux_35_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1WFRKykbOpOvG63BVzJ0_v0qMEovbHgmZ/gviz/tq?"
        "tqx=out:csv&gid=1855025372"
    )
    albalux_35_sheet_web_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1WFRKykbOpOvG63BVzJ0_v0qMEovbHgmZ/edit?"
        "gid=1855025372#gid=1855025372"
    )
    alpargatas_iberia_35_duplicados_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1WjQ8gOBTtyY1_ZuMM28V81Xl7n028M9-/gviz/tq?"
        "tqx=out:csv&gid=694220756"
    )
    alpargatas_iberia_35_duplicados_sheet_web_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1WjQ8gOBTtyY1_ZuMM28V81Xl7n028M9-/edit?"
        "gid=694220756#gid=694220756"
    )
    ripholia_competitivos_15_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1lHoM0ao4IMugsk4sacUpnuD9OBpHxLEA/gviz/tq?"
        "tqx=out:csv&gid=1428560558"
    )
    ripholia_competitivos_15_sheet_web_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1lHoM0ao4IMugsk4sacUpnuD9OBpHxLEA/edit?"
        "gid=1428560558#gid=1428560558"
    )
    image_sheet_csv_url: str = (
        "https://docs.google.com/spreadsheets/d/"
        "1QJ0c09aTCYljqNZOZM6SRGzYMag1QsNKG7N1LyJGaKg/export?"
        "format=csv&gid=0"
    )

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False)

    @property
    def database_path(self) -> Path:
        return self.data_dir / "planillas.db"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()
