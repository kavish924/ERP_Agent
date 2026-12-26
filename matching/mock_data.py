"""
Mock purchase order / goods receipt data source, standing in for a real ERP read API.
Swap this module out for a real Odoo/ERP adapter without touching the matching logic below.
"""

from pydantic import BaseModel


class POLine(BaseModel):
    sku: str
    description: str
    quantity: float
    unit_price: float


class PurchaseOrder(BaseModel):
    po_number: str
    vendor_name: str
    lines: list[POLine]


class GRNLine(BaseModel):
    sku: str
    quantity_received: float


class GoodsReceipt(BaseModel):
    po_number: str
    lines: list[GRNLine]


# Fixtures deliberately line up with the Week 1 synthetic invoices in data/eval/extraction_golden.json
# so matching can be tested end-to-end without needing real PO/GRN integration.
MOCK_POS: dict[str, PurchaseOrder] = {
    "PO-1001": PurchaseOrder(
        po_number="PO-1001",
        vendor_name="Acme Office Supplies",
        lines=[
            POLine(sku="PAPER-REAM", description="Copy Paper Ream", quantity=10, unit_price=4.50),
            POLine(sku="STAPLER-01", description="Stapler", quantity=2, unit_price=12.00),
            POLine(sku="INK-CART-01", description="Ink Cartridge", quantity=3, unit_price=22.50),
        ],
    ),
    "PO-2002": PurchaseOrder(
        po_number="PO-2002",
        vendor_name="Northgate Hardware Co",
        lines=[
            POLine(sku="BOLT-M6", description="Hex Bolts M6", quantity=50, unit_price=0.20),
            POLine(sku="GLOVE-SAFE", description="Safety Gloves", quantity=5, unit_price=6.75),
            POLine(sku="TAPE-DUCT", description="Duct Tape", quantity=8, unit_price=3.10),
        ],
    ),
    "PO-3003": PurchaseOrder(
        po_number="PO-3003",
        vendor_name="BlueRiver Catering",
        lines=[
            POLine(sku="PLATTER-SAND", description="Sandwich Platter", quantity=4, unit_price=28.00),
            POLine(sku="URN-COFFEE", description="Coffee Urn", quantity=2, unit_price=15.00),
        ],
    ),
}

MOCK_GRNS: dict[str, GoodsReceipt] = {
    "PO-1001": GoodsReceipt(
        po_number="PO-1001",
        lines=[
            GRNLine(sku="PAPER-REAM", quantity_received=10),
            GRNLine(sku="STAPLER-01", quantity_received=2),
            GRNLine(sku="INK-CART-01", quantity_received=3),
        ],
    ),
    "PO-2002": GoodsReceipt(
        po_number="PO-2002",
        lines=[
            GRNLine(sku="BOLT-M6", quantity_received=50),
            GRNLine(sku="GLOVE-SAFE", quantity_received=4),  # deliberately short — invoice bills for 5
            GRNLine(sku="TAPE-DUCT", quantity_received=8),
        ],
    ),
    # PO-3003 has NO GRN entry on purpose — exercises the 2-way-only path (no GRN yet)
}


def get_po(po_number: str) -> PurchaseOrder | None:
    return MOCK_POS.get(po_number)


def get_grn(po_number: str) -> GoodsReceipt | None:
    return MOCK_GRNS.get(po_number)
