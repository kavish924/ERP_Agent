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


# Added for the pipeline-vs-agent eval (data/eval/compare_cases.json).
MOCK_POS.update(
    {
        "PO-5005": PurchaseOrder(
            po_number="PO-5005",
            vendor_name="Brightline Electrical",
            lines=[
                POLine(sku="LED-PANEL", description="LED Panel Light", quantity=20, unit_price=18.00),
                POLine(sku="CABLE-50M", description="Cable Reel 50m", quantity=4, unit_price=12.50),
            ],
        ),
        "PO-5010": PurchaseOrder(
            po_number="PO-5010",
            vendor_name="Brightline Electrical",
            lines=[
                POLine(sku="FUSE-KIT", description="Fuse Kit", quantity=3, unit_price=15.00),
            ],
        ),
        "PO-6006": PurchaseOrder(
            po_number="PO-6006",
            vendor_name="Summit Lab Supply",
            lines=[
                POLine(sku="GLOVE-NIT", description="Nitrile Gloves Box", quantity=10, unit_price=9.00),
                POLine(sku="PIPETTE-01", description="Pipette Set", quantity=5, unit_price=14.00),
            ],
        ),
        "PO-6100": PurchaseOrder(
            po_number="PO-6100",
            vendor_name="Summit Lab Supply",
            lines=[
                POLine(sku="TIPS-BOX", description="Pipette Tips Box", quantity=8, unit_price=6.50),
            ],
        ),
        "PO-7007": PurchaseOrder(
            po_number="PO-7007",
            vendor_name="Harbor Logistics",
            lines=[
                POLine(sku="PALLET-WRAP", description="Pallet Wrap Roll", quantity=6, unit_price=22.00),
            ],
        ),
        "PO-8008": PurchaseOrder(
            po_number="PO-8008",
            vendor_name="Keystone IT Solutions",
            lines=[
                POLine(sku="LAPTOP-14", description="Laptop 14 inch", quantity=4, unit_price=1450.00),
            ],
        ),
        "PO-8100": PurchaseOrder(
            po_number="PO-8100",
            vendor_name="Keystone IT Solutions",
            lines=[
                POLine(sku="MONITOR-27", description="Monitor 27 inch", quantity=3, unit_price=180.00),
            ],
        ),
        "PO-9009": PurchaseOrder(
            po_number="PO-9009",
            vendor_name="Cedar Print Co",
            lines=[
                POLine(sku="BIZCARD-BOX", description="Business Cards Box", quantity=10, unit_price=25.00),
            ],
        ),
        "PO-9100": PurchaseOrder(
            po_number="PO-9100",
            vendor_name="Pinewood Facilities",
            lines=[
                POLine(sku="MAINT-ANNUAL", description="Annual Maintenance", quantity=1, unit_price=462.96),
            ],
        ),
        "PO-9200": PurchaseOrder(
            po_number="PO-9200",
            vendor_name="Cedar Print Co",
            lines=[
                POLine(sku="LETTERHEAD", description="Letterhead Pack", quantity=5, unit_price=30.00),
            ],
        ),
    }
)

MOCK_GRNS.update(
    {
        "PO-5005": GoodsReceipt(
            po_number="PO-5005",
            lines=[
                GRNLine(sku="LED-PANEL", quantity_received=20),
                GRNLine(sku="CABLE-50M", quantity_received=4),
            ],
        ),
        "PO-5010": GoodsReceipt(
            po_number="PO-5010",
            lines=[
                GRNLine(sku="FUSE-KIT", quantity_received=3),
            ],
        ),
        "PO-6006": GoodsReceipt(
            po_number="PO-6006",
            lines=[
                GRNLine(sku="GLOVE-NIT", quantity_received=10),
                GRNLine(sku="PIPETTE-01", quantity_received=5),
            ],
        ),
        "PO-6100": GoodsReceipt(
            po_number="PO-6100",
            lines=[
                GRNLine(sku="TIPS-BOX", quantity_received=8),
            ],
        ),
        "PO-8008": GoodsReceipt(
            po_number="PO-8008",
            lines=[
                GRNLine(sku="LAPTOP-14", quantity_received=4),
            ],
        ),
        "PO-8100": GoodsReceipt(
            po_number="PO-8100",
            lines=[
                GRNLine(sku="MONITOR-27", quantity_received=3),
            ],
        ),
        "PO-9009": GoodsReceipt(
            po_number="PO-9009",
            lines=[
                GRNLine(sku="BIZCARD-BOX", quantity_received=8),
            ],
        ),
        "PO-9100": GoodsReceipt(
            po_number="PO-9100",
            lines=[
                GRNLine(sku="MAINT-ANNUAL", quantity_received=1),
            ],
        ),
        "PO-9200": GoodsReceipt(
            po_number="PO-9200",
            lines=[
                GRNLine(sku="LETTERHEAD", quantity_received=5),
            ],
        ),
    }
)
# PO-7007 has no GRN: a 2-way match. PO-9009 received 8 of 10 boxes.


def get_po(po_number: str) -> PurchaseOrder | None:
    return MOCK_POS.get(po_number)


def get_grn(po_number: str) -> GoodsReceipt | None:
    return MOCK_GRNS.get(po_number)
