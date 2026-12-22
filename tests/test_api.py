import csv

import pytest
from fastapi.testclient import TestClient

from api import app as inventory_api


@pytest.fixture

def client(tmp_path, monkeypatch):
    products_file = tmp_path / "products.csv"
    with products_file.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=("id", "name", "quantity", "unit"))
        writer.writeheader()
        writer.writerows(
            [
                {"id": 1, "name": "Cafe arabica", "quantity": 20, "unit": "bolsas"},
                {"id": 2, "name": "Leche de avena", "quantity": 8, "unit": "litros"},
            ]
        )

    monkeypatch.setattr(inventory_api, "PRODUCTS_FILE", products_file)
    with TestClient(inventory_api.app) as test_client:
        yield test_client


def test_get_inventory_returns_all_products(client):
    response = client.get("/inventory")

    assert response.status_code == 200
    assert [product["name"] for product in response.json()] == ["Cafe arabica", "Leche de avena"]


def test_post_inventory_creates_product_with_201(client):
    response = client.post(
        "/inventory",
        json={"name": "Vasos de carton", "quantity": 50, "unit": "unidades"},
    )

    assert response.status_code == 201
    assert response.json() == {
        "id": 3,
        "name": "Vasos de carton",
        "quantity": 50,
        "unit": "unidades",
    }


def test_post_inventory_rejects_duplicate_name_case_insensitively(client):
    response = client.post(
        "/inventory",
        json={"name": "CAFE ARABICA", "quantity": 2, "unit": "bolsas"},
    )

    assert response.status_code == 409
    assert "Ya existe" in response.json()["detail"]


def test_patch_inventory_updates_stock(client):
    response = client.patch("/inventory/1", json={"delta": -3})

    assert response.status_code == 200
    assert response.json()["quantity"] == 17


def test_patch_inventory_returns_404_for_unknown_id(client):
    response = client.patch("/inventory/999", json={"delta": 1})

    assert response.status_code == 404
    assert "no encontrado" in response.json()["detail"]


def test_patch_inventory_rejects_negative_result_and_reports_current_stock(client):
    response = client.patch("/inventory/2", json={"delta": -9})

    assert response.status_code == 400
    assert "stock actual: 8.0 litros" in response.json()["detail"]


def test_get_alerts_uses_configurable_threshold(client):
    response = client.get("/inventory/alerts", params={"threshold": 10})

    assert response.status_code == 200
    assert [product["id"] for product in response.json()] == [2]

    higher_threshold = client.get("/inventory/alerts", params={"threshold": 21})
    assert [product["id"] for product in higher_threshold.json()] == [1, 2]


def test_created_product_persists_after_reloading_csv(client, monkeypatch):
    products_file = inventory_api.PRODUCTS_FILE
    created = client.post(
        "/inventory",
        json={"name": "Azucar", "quantity": 12, "unit": "kg"},
    )
    assert created.status_code == 201

    # Simula volver a leer el almacenamiento persistente del CSV.
    monkeypatch.setattr(inventory_api, "PRODUCTS_FILE", products_file)
    reloaded_products = inventory_api.read_products()

    assert any(
        product["id"] == created.json()["id"] and product["name"] == "Azucar"
        for product in reloaded_products
    )
