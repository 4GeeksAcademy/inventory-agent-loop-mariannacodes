import csv
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, field_validator


ROOT_DIR = Path(__file__).resolve().parent.parent
PRODUCTS_FILE = ROOT_DIR / "products.csv"
FIELDS = ("id", "name", "quantity", "unit")
inventory_lock = Lock()
load_dotenv(ROOT_DIR / ".env")


class ProductCreate(BaseModel):
    name: str
    quantity: float = Field(ge=0, allow_inf_nan=False)
    unit: str

    @field_validator("name", "unit")
    @classmethod
    def require_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El campo no puede estar vacio")
        return value


class StockAdjustment(BaseModel):
    delta: float = Field(allow_inf_nan=False)


def read_products() -> list[dict]:
    with PRODUCTS_FILE.open(newline="", encoding="utf-8") as file:
        return [
            {
                "id": int(row["id"]),
                "name": row["name"],
                "quantity": float(row["quantity"]),
                "unit": row["unit"],
            }
            for row in csv.DictReader(file)
        ]


def write_products(products: list[dict]) -> None:
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", newline="", encoding="utf-8", dir=PRODUCTS_FILE.parent, delete=False
        ) as file:
            temporary_path = file.name
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(products)
        os.replace(temporary_path, PRODUCTS_FILE)
    finally:
        if temporary_path is not None and os.path.exists(temporary_path):
            os.unlink(temporary_path)


@asynccontextmanager
async def lifespan(app: FastAPI):
    with inventory_lock:
        if not PRODUCTS_FILE.exists():
            write_products([
                {"id": 1, "name": "Cafe arabica", "quantity": 20, "unit": "bolsas"},
                {"id": 2, "name": "Leche de avena", "quantity": 8, "unit": "litros"},
                {"id": 3, "name": "Vasos de carton", "quantity": 150, "unit": "unidades"},
                {"id": 4, "name": "Azucar", "quantity": 25, "unit": "kg"},
                {"id": 5, "name": "Chocolate en polvo", "quantity": 6, "unit": "kg"},
                {"id": 6, "name": "Servilletas", "quantity": 300, "unit": "unidades"},
            ])
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/inventory")
def get_inventory():
    with inventory_lock:
        return read_products()


@app.get("/inventory/alerts")
def get_alerts(threshold: float = Query(default=float(os.getenv("LOW_STOCK_THRESHOLD", "10")), allow_inf_nan=False)):
    with inventory_lock:
        return [product for product in read_products() if product["quantity"] < threshold]


@app.post("/inventory", status_code=201)
def create_product(body: ProductCreate):
    with inventory_lock:
        products = read_products()
        if any(product["name"].casefold() == body.name.casefold() for product in products):
            raise HTTPException(status_code=409, detail="Ya existe un producto con ese nombre")
        product = {"id": max((item["id"] for item in products), default=0) + 1, **body.model_dump()}
        products.append(product)
        write_products(products)
        return product


@app.patch("/inventory/{product_id}")
def adjust_inventory(product_id: int, body: StockAdjustment):
    with inventory_lock:
        products = read_products()
        for product in products:
            if product["id"] == product_id:
                updated_quantity = product["quantity"] + body.delta
                if updated_quantity < 0:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Stock insuficiente; stock actual: {product['quantity']} {product['unit']}",
                    )
                if not float("-inf") < updated_quantity < float("inf"):
                    raise HTTPException(status_code=400, detail="La cantidad resultante es demasiado grande")
                product["quantity"] = updated_quantity
                write_products(products)
                return product
        raise HTTPException(status_code=404, detail="Producto no encontrado")