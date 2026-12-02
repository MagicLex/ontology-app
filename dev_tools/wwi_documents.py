# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0

"""Write the wwi example's documents into
``auto_ontology/documents/tests/fixtures/wwi/`` and their Swedish set into
``auto_ontology/documents/tests/fixtures/wwi_sv/``.

Five small files about the Wide World Importers sales example, one per format
the document reader takes: a glossary as PDF, a guide as DOCX, a code list as
XLSX, a Markdown handbook that is glossary, guide and data dictionary at once,
and a PDF whose second page has no text layer, only a picture of its text; and
in Swedish, a glossary as PDF and a guide as DOCX over the same example.
They are the unit tests' input, the loadtest's documents and the labelled sets
whose items each ``expected.yaml`` lists: the Terms a correct extraction keeps
(the organisation's own vocabulary, and generic words that define a Term the
system has, ``system``), with definitions, synonyms and codes; what it must
not make a Term of (``not_terms``: codes, identifiers and names that hold
one, bare abbreviations, generic words no Term has, rows of code lists,
labels of rows that name columns, labels of a document's own notation, values
listed in a sentence and phrases that describe a column or a quantity);
acronyms; how terms relate (kinds of, parts of and named
relationships with a cardinality), kept or refused for an end that is no
Term or that no document defines; processes with ordered steps, roles and
systems; business rules; and the
data dictionary's tables and columns. The PDFs are written by hand (Helvetica
in WinAnsiEncoding), and every file comes out the same byte for byte on each
run.

Run: uv run python -m dev_tools.wwi_documents
"""

from __future__ import annotations

import io
import re
import textwrap
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "auto_ontology" / "documents" / "tests" / "fixtures"
OUTPUT = FIXTURES / "wwi"
OUTPUT_SV = FIXTURES / "wwi_sv"

#: A fixed date for the DOCX and XLSX properties and zip entries.
_FIXED = datetime(2026, 12, 1, 12, 0, 0)
_PAGE = (595, 842)
_MARGIN = 72

TERMS = [
    (
        "Customer",
        "A business that buys products from Wide World Importers, such as a "
        "novelty shop, a supermarket or a gift store.",
        "client, buyer; Swedish: kund",
    ),
    (
        "Sales order",
        "A customer's request for one or more products on one date, taken by "
        "a salesperson.",
        "order; Swedish: försäljningsorder",
    ),
    (
        "Order line",
        "One product on a sales order, with its quantity and unit price.",
        "line item; Swedish: orderrad",
    ),
    (
        "Revenue",
        "The quantity times the unit price, summed over the order lines of "
        "delivered and shipped orders. Cancelled orders carry no revenue.",
        "sales, turnover; Swedish: intäkt, omsättning",
    ),
    (
        "Customer category",
        "The kind of shop a customer runs: Novelty Shop, Supermarket, Gift "
        "Store, Computer Store or Corporate.",
        "customer segment; Swedish: kundkategori",
    ),
    (
        "Sales territory",
        "The region a state or province belongs to for sales reporting, such "
        "as West or Northeast.",
        "region; Swedish: säljdistrikt",
    ),
    (
        "Credit limit",
        "The largest amount a customer may owe Wide World Importers at one "
        "time, in US dollars.",
        "credit line; Swedish: kreditgräns",
    ),
    (
        "Stock on hand",
        "The units of a product in the warehouse now.",
        "inventory level; Swedish: lagersaldo",
    ),
]

#: The glossary's third page: Wide World Importers' own words, generic
#: words, an abbreviation with a definition (DSO) and one without (EAN), and
#: a table's name; then a sentence that names the sales tables.
MORE_TERMS = [
    (
        "Buying group",
        "A group of customers, such as Tailspin Toys or Wingtip Toys, that "
        "agrees one price list for all its members.",
        "Swedish: inköpsgrupp",
    ),
    (
        "Chiller stock",
        "Products that must be kept between 3 and 4 degrees, such as the "
        "chocolate frogs; a pick list holds them last.",
        "cold stock; Swedish: kylvara",
    ),
    (
        "DSO",
        "Days sales outstanding: the average number of days between an invoice "
        "and its payment, over the last 90 days.",
        "Swedish: kundkredittid",
    ),
    ("EAN", "European Article Number.", ""),
    (
        "Product",
        "An item Wide World Importers sells, such as a mug or a toy.",
        "Swedish: produkt",
    ),
    ("User", "A person who signs in to the order system.", ""),
    (
        "SALES_ORDER_LINES",
        "The table that holds one row per product on a sales order.",
        "",
    ),
]
TABLES_SENTENCE = (
    "The sales tables are sales_orders, sales_order_lines, sales_customers and "
    "sales_products."
)
#: The glossary's fourth page: generic words whose nearest Term by meaning
#: is another thing (Order date, Unit price), one a Term of the system has
#: as a synonym (Order), a term defined by its translation alone, one
#: defined by its own name with its abbreviation in brackets, a word of the
#: organisation's own that a Term of the system has as a synonym (Stock
#: item) and one whose nearest Term by meaning is another thing (Frog run).
DESK_TERMS = [
    ("Order", "The order desk's short name for a sales order.", ""),
    ("Order date", "The day a customer places a sales order.", "Swedish: orderdatum"),
    (
        "Unit price",
        "What one unit of a product costs on the price list.",
        "Swedish: styckpris",
    ),
    ("Dispatch note", "Följesedel.", "Swedish: följesedel"),
    ("Net sales value", "Net sales value (NSV).", ""),
    (
        "Stock item",
        "The warehouse's own name for a product, as its stock records list it.",
        "",
    ),
    (
        "Frog run",
        "The order desk's name for a sales order of chiller stock only, which "
        "ships the day it is taken.",
        "",
    ),
]

#: The Terms the labelled system has, as compile names them after the
#: dictionary's tables, in its order, each described as the dictionary
#: describes its table; a generic word a document defines adds its
#: definition to one of them.
SYSTEM_TERMS = ["Sales Order", "Sales Order Line", "Customer", "Product"]
#: The synonyms compile gave the system's Terms.
SYSTEM_SYNONYMS = {"Sales Order": ["Order"], "Product": ["Stock item"]}
#: The organisation's own words that are a Term of the system, by a synonym
#: of it: an addition to that Term, which stays one of the Terms from data.
OWN_MATCHES = {"Stock item": "Product"}
#: The generic words the documents define, and the Term of the system each
#: is, by name, synonym or meaning; ``None`` for one no Term is.
GENERIC = {
    "Customer": "Customer",
    "Sales order": "Sales Order",
    "Order line": "Sales Order Line",
    "Product": "Product",
    "Order": "Sales Order",
    "Order date": None,
    "Unit price": None,
    "Revenue": None,
    "Customer category": None,
    "Sales territory": None,
    "Credit limit": None,
    "Stock on hand": None,
    "User": None,
    "Price list": None,
    "Month end": None,
    "Delivered": None,
    "Shipped": None,
    "Cancelled": None,
    "Dry goods": None,
    **{name: None for name in ("Novelty Shop", "Supermarket", "Gift Store")},
    **{name: None for name in ("Computer Store", "Corporate")},
}

#: How the glossary's terms relate (HWORKS-3942 plan D5): ``(type, term,
#: other term, name, cardinality, statement)``, ``IS_A`` for "is a kind of",
#: ``PART_OF`` for "is part of" and ``RELATED_TO`` for a named relationship.
#: An end that is a generic word no Term has, or a word no document
#: defines (:data:`UNDEFINED_ENDS`), makes the relation no statement of the
#: ontology.
GLOSSARY_RELATIONS = [
    (
        "IS_A",
        "Corporate customer",
        "Customer",
        None,
        None,
        "A corporate customer is a kind of customer.",
    ),
    (
        "IS_A",
        "Novelty item",
        "Product",
        None,
        None,
        "A novelty item is a kind of product.",
    ),
    (
        "IS_A",
        "Chiller stock",
        "Product",
        None,
        None,
        "Chiller stock is a kind of product.",
    ),
    (
        "PART_OF",
        "Order line",
        "Sales order",
        None,
        None,
        "An order line is part of a sales order.",
    ),
    (
        "PART_OF",
        "City",
        "State or province",
        None,
        None,
        "A city is part of a state or province.",
    ),
    (
        "PART_OF",
        "Customer",
        "Buying group",
        None,
        None,
        "A customer is part of a buying group.",
    ),
    (
        "RELATED_TO",
        "Customer",
        "Sales order",
        "places",
        "one to many",
        "A customer places sales orders: one customer places many sales orders.",
    ),
    (
        "IS_A",
        "Frog run",
        "Sales order",
        None,
        None,
        "A frog run is a kind of sales order.",
    ),
    (
        "PART_OF",
        "Frog run",
        "Dock slot",
        None,
        None,
        "A frog run is part of a dock slot.",
    ),
]

ACRONYMS = [
    ("WWI", "Wide World Importers"),
    ("SO", "Sales order"),
    ("SKU", "Stock keeping unit, the code of one product"),
    ("AR", "Accounts receivable"),
    ("DSO", "Days sales outstanding"),
    ("ETA", "Estimated time of arrival"),
    ("EAN", "European Article Number"),
]

PROCESSES = [
    (
        "Taking a sales order",
        [
            (
                "Salesperson",
                "Order system",
                "The salesperson records the order in the order system with "
                "the customer and the order date.",
            ),
            (
                "Credit controller",
                "Order system",
                "The order system checks the customer's credit limit; an order "
                "over the remaining credit waits until the credit controller "
                "approves it.",
            ),
            (
                "Salesperson",
                "Order system",
                "The salesperson adds an order line per product with the "
                "quantity and the unit price from the price list.",
            ),
            (
                "Warehouse picker",
                "Warehouse management system",
                "The warehouse picker picks the goods and the order's status "
                "becomes Shipped when they leave the warehouse.",
            ),
        ],
    ),
    (
        "Handling a return",
        [
            (
                "Customer service agent",
                "CRM",
                "The customer service agent registers the return in the CRM "
                "with the order number.",
            ),
            (
                "Warehouse picker",
                "Warehouse management system",
                "The warehouse receives the returned goods and checks them.",
            ),
            (
                "Finance clerk",
                "Finance system",
                "The finance clerk issues a credit note in the finance system.",
            ),
            (
                "Customer service agent",
                "Order system",
                "The customer service agent sets the order's status to "
                "Cancelled when every line of it is returned.",
            ),
        ],
    ),
]

GUIDE_RULES = [
    "An order with status Cancelled is left out of revenue.",
    "Revenue is counted on the order date, not on the delivery date.",
    "Unit prices are stored in US cents and shown in dollars.",
]
#: The guide's statements of how its terms relate (plan D5).
GUIDE_RELATIONS = [
    (
        "IS_A",
        "Credit note",
        "Invoice",
        None,
        None,
        "A credit note is a kind of invoice.",
    ),
    (
        "PART_OF",
        "Pick list",
        "Shipment",
        None,
        None,
        "A pick list is part of a shipment.",
    ),
    (
        "RELATED_TO",
        "Salesperson",
        "Sales order",
        "takes",
        "one to many",
        "A salesperson takes sales orders: one salesperson takes many sales orders.",
    ),
    (
        "RELATED_TO",
        "Sales order",
        "Invoice",
        "is invoiced by",
        "one to one",
        "A sales order is invoiced by one invoice: one sales order, one invoice.",
    ),
    (
        "RELATED_TO",
        "Pick wave",
        "Chiller stock",
        "holds",
        "one to many",
        "A pick wave holds chiller stock: one pick wave holds many chiller stock "
        "products.",
    ),
]

ORDER_STATUSES = [
    (
        "D",
        "Delivered",
        "The customer has received every line of the order.",
        "yes",
    ),
    ("S", "Shipped", "The goods have left the warehouse.", "yes"),
    (
        "C",
        "Cancelled",
        "The order was cancelled or every line was returned.",
        "no",
    ),
]
CUSTOMER_CATEGORIES = [
    ("Novelty Shop", "A shop that sells novelty items and gifts."),
    ("Supermarket", "A grocery chain store."),
    ("Gift Store", "A shop that sells gifts and cards."),
    ("Computer Store", "A shop that sells computers and accessories."),
    ("Corporate", "A company that buys for its own staff."),
]
STOCK_CLASSES = [
    ("CH", "Chiller stock", "Products kept between 3 and 4 degrees; picked last."),
    ("DG", "Dry goods", "Products kept at room temperature."),
]
#: Code lists whose rows say no more than their labels: the codes of the
#: buying groups, which belong to the Term Buying group, and of the delivery
#: methods, which belong to no Term.
BUYING_GROUPS = [
    ("TT", "Tailspin Toys", "Tailspin Toys"),
    ("WT", "Wingtip Toys", "Wingtip Toys"),
]
DELIVERY_METHODS = [("CO", "Courier"), ("PU", "Pickup"), ("PT", "Post")]
#: Rows that name the system's columns: what each group of columns means,
#: the columns and a note. They describe those columns.
ORDER_FIGURES = [
    (
        "Order amounts",
        "sales_order_lines.quantity, sales_order_lines.unit_price",
        "Per order line.",
    ),
    ("Order dates", "sales_orders.order_date", "In the warehouse's time zone."),
    ("Credit", "sales_customers.credit_limit", ""),
]
TERRITORIES = [
    ("West", "California, Washington"),
    ("Southwest", "Texas"),
    ("Northeast", "New York, Massachusetts"),
    ("Southeast", "Florida, Georgia"),
    ("Great Lakes", "Illinois"),
]

DICTIONARY = [
    (
        "sales_orders",
        "One row per sales order: who ordered, when, who sold it and its status.",
        [
            ("order_id", "The order's number, unique per order."),
            ("customer_id", "The customer who placed the order."),
            ("order_date", "The day the order was taken."),
            ("salesperson", "The salesperson who took the order."),
            ("status", "Delivered, Shipped or Cancelled."),
        ],
    ),
    (
        "sales_order_lines",
        "One row per product on a sales order.",
        [
            ("order_line_id", "The line's number, unique per line."),
            ("order_id", "The order the line belongs to."),
            ("product_id", "The product ordered."),
            ("quantity", "Units ordered."),
            ("unit_price", "Price of one unit in US cents when the order was taken."),
        ],
    ),
    (
        "sales_customers",
        "One row per customer.",
        [
            ("customer_id", "The customer's number."),
            ("name", "The customer's trading name."),
            ("category", "The customer category, such as Gift Store."),
            ("city_id", "The city of the customer's main shop."),
            ("credit_limit", "The customer's credit limit in US cents."),
            ("account_opened", "The day the customer's account was opened."),
        ],
    ),
    (
        "sales_products",
        "One row per product the company sells.",
        [
            ("product_id", "The product's number."),
            ("name", "The product's name."),
            ("category", "Novelty, Toys, Mugs, Packaging or Clothing."),
            ("unit_price", "The list price of one unit in US cents."),
            ("stock_on_hand", "Units in the warehouse now."),
        ],
    ),
]

#: The name the handbook's dictionary gives a table beside its own, in its
#: section's heading: the source table's, by which the handbook's other
#: tables name its columns.
SOURCE_NAMES = {"sales_products": "STOCK_ITEMS"}
#: Rows of the handbook that name columns by a table's source name.
REPORT_FIGURES = [
    (
        "Shelf value",
        "`STOCK_ITEMS.unit_price`, `STOCK_ITEMS.stock_on_hand`",
        "The list price times the units in the warehouse.",
    ),
    ("Range split", "`STOCK_ITEMS.category`", "One line of the report per category."),
]
#: A code list written as code = label, under a heading no Term is.
RETURN_REASONS = [("DM", "Damaged in transit"), ("WI", "Wrong item sent")]

#: Terms the handbook defines in a sentence of prose, the name in bold:
#: the definition is the whole sentence.
HANDBOOK_PROSE = [
    (
        "Frog pallet",
        "A **frog pallet** is a pallet that carries chiller stock only and is "
        "loaded last.",
    ),
    ("Blue lane", "**Blue lanes** are the picking aisles next to the loading dock."),
]

HANDBOOK_GLOSSARY = [
    ("Backorder", "An order line that waits for stock.", "Swedish: restorder"),
    (
        "Price list",
        "The unit price of every product, valid from a date.",
        "Swedish: prislista",
    ),
    (
        "Month end",
        "The last calendar day of a month, when revenue is reported.",
        "Swedish: månadsskifte",
    ),
    (
        "Pick wave",
        "A batch of sales orders the warehouse picks together; a new wave "
        "starts every two hours.",
        "Swedish: plockvåg",
    ),
    # Its definition names a column: no code of the term.
    (
        "Frog floor",
        "The stock on hand, `stock_on_hand`, below which chiller stock is "
        "ordered again.",
        "Swedish: grodgolv",
    ),
]
#: A sentence that lists values of a thing: none of them is a term.
LISTED_VALUES = (
    "A backorder can be supplier-held, customs-held or dock-split.",
    ("Supplier-held", "Customs-held", "Dock-split"),
)
#: The marks the order desk annotates the dictionary's columns with: the
#: handbook's own notation, no terms.
MARKS = [
    ("Desk-checked", "The description was confirmed against the order system."),
    (
        "Name-guessed",
        "The description was taken from the column's name and is not confirmed.",
    ),
    ("Cross-table", "The column means the same in every sales table."),
]
#: Phrases that describe columns and quantities: no terms. The first holds
#: identifiers and the second is cited by a sentence about a column: each
#: is given as a model lists it, its name ``name`` and its definition
#: ``definition``. The third is named for the labels only.
COLUMN_PHRASES = [
    {
        "name": "Amounts in `unit_price` and `credit_limit`",
        "reason": "identifier",
        "quote": "Amounts in `unit_price` and `credit_limit` are US cents.",
        "definition": "are US cents.",
    },
    {
        "name": "Agreed credit ceiling",
        "reason": "column phrase",
        "quote": "`sales_customers.credit_limit` is the **agreed credit ceiling** "
        "of a customer.",
        "definition": "`sales_customers.credit_limit` is the agreed credit "
        "ceiling of a customer.",
    },
    {
        "name": "Quantity",
        "reason": "column phrase",
        "quote": "Quantities are counted in units, never in cases.",
    },
]
CLOSE_STEPS = [
    (
        "Finance clerk",
        "Finance system",
        "The finance clerk exports the month's invoices.",
    ),
    (
        "Finance clerk",
        "Order system",
        "The finance clerk compares the invoiced orders with the shipped orders "
        "of the month.",
    ),
    (
        "Sales manager",
        "Reporting",
        "The sales manager approves the month's revenue report.",
    ),
]
HANDBOOK_RULES = [
    "A month is closed on the third working day of the next month.",
    "sales_order_lines joins sales_orders on order_id.",
]
#: The handbook's statements of how its terms relate (plan D5).
HANDBOOK_RELATIONS = [
    (
        "IS_A",
        "Backorder",
        "Order line",
        None,
        None,
        "A backorder is a kind of order line.",
    ),
    (
        "PART_OF",
        "State or province",
        "Sales territory",
        None,
        None,
        "A state or province is part of a sales territory.",
    ),
    (
        "RELATED_TO",
        "Product",
        "Order line",
        "appears on",
        "one to many",
        "A product appears on order lines: one product appears on many order lines.",
    ),
    (
        "RELATED_TO",
        "Pick wave",
        "Sales order",
        "groups",
        "one to many",
        "A pick wave groups sales orders: one pick wave groups many sales orders.",
    ),
]

# region The Swedish set

#: The labels of a glossary PDF and a guide DOCX, by language.
WORDS = {
    "en": {
        "glossary": "Wide World Importers: sales glossary",
        "terms": "Terms",
        "more": "More terms",
        "desk": "Order desk words",
        "acronyms": "Acronyms",
        "relate": "How the terms relate",
        "synonyms": "Synonyms",
        "foreign": "Swedish: ",
        "guide": "Wide World Importers: order to delivery guide",
        "guide_intro": (
            "This guide describes how Wide World Importers takes a sales order "
            "and how it handles a return, who does each step and in which system."
        ),
        "roles": "Roles",
        "rules": "Business rules",
        "relations": "Orders, invoices and shipments",
        "table": "Roles and systems",
        "header": ("Role", "System", "Process"),
    },
    "sv": {
        "glossary": "Wide World Importers: ordlista för försäljning",
        "terms": "Termer",
        "more": "Fler termer",
        "desk": "Orderdeskens ord",
        "acronyms": "Förkortningar",
        "relate": "Hur termerna hänger ihop",
        "synonyms": "Synonymer",
        "foreign": "engelska: ",
        "guide": "Wide World Importers: guide från order till leverans",
        "guide_intro": (
            "Den här guiden beskriver hur Wide World Importers tar emot en "
            "försäljningsorder och hur en retur hanteras, vem som gör varje steg "
            "och i vilket system."
        ),
        "roles": "Roller",
        "rules": "Affärsregler",
        "relations": "Order, fakturor och plockvågor",
        "table": "Roller och system",
        "header": ("Roll", "System", "Process"),
    },
}

SV_TERMS = [
    (
        "Kund",
        "Ett företag som köper produkter av Wide World Importers, till exempel "
        "en presentbutik eller en stormarknad.",
        "köpare; engelska: customer",
    ),
    (
        "Försäljningsorder",
        "En kunds beställning av en eller flera produkter på ett datum, tagen "
        "av en säljare.",
        "order; engelska: sales order",
    ),
    (
        "Orderrad",
        "En produkt på en försäljningsorder, med antal och styckpris.",
        "engelska: order line",
    ),
    (
        "Kreditgräns",
        "Det högsta belopp en kund får vara skyldig Wide World Importers vid "
        "ett tillfälle, i amerikanska dollar.",
        "engelska: credit limit",
    ),
    (
        "Inköpsgrupp",
        "En grupp kunder, till exempel Tailspin Toys eller Wingtip Toys, som "
        "har en gemensam prislista för alla sina medlemmar.",
        "engelska: buying group",
    ),
    (
        "Kylvara",
        "En produkt som måste förvaras mellan 3 och 4 grader, till exempel "
        "chokladgrodorna; en plocklista tar kylvarorna sist.",
        "engelska: chiller stock",
    ),
]
SV_MORE_TERMS = [
    (
        "DSO",
        "Kundkredittid: det genomsnittliga antalet dagar mellan en faktura och "
        "dess betalning, under de senaste 90 dagarna.",
        "engelska: days sales outstanding",
    ),
    ("EAN", "Europeiskt artikelnummer.", ""),
    ("Användare", "En person som loggar in i ordersystemet.", ""),
    (
        "Produkt",
        "En vara som Wide World Importers säljer, till exempel en mugg eller en "
        "leksak.",
        "engelska: product",
    ),
    ("SALES_CUSTOMERS", "Tabellen med en rad per kund.", ""),
    (
        "Plockvåg",
        "En grupp försäljningsorder som lagret plockar tillsammans; en ny våg "
        "startar varannan timme.",
        "engelska: pick wave",
    ),
]
SV_DESK_TERMS = [
    (
        "Orderdatum",
        "Den dag en kund lägger en försäljningsorder.",
        "engelska: order date",
    ),
    ("Restorder", "Backorder.", "engelska: backorder"),
]
SV_PROSE_HEADING = "Lagrets ord"
SV_PROSE = [
    ("Grodpall", "En grodpall är en pall som bara bär kylvaror och lastas sist."),
]
SV_LISTED_VALUES = (
    "En plockvåg kan vara kylstyrd, tullstoppad eller kajdelad.",
    ("Kylstyrd", "Tullstoppad", "Kajdelad"),
)
SV_TABLES_SENTENCE = (
    "Försäljningstabellerna heter sales_orders, sales_order_lines, "
    "sales_customers och sales_products."
)
SV_GENERIC = {
    "Kund": "Customer",
    "Försäljningsorder": "Sales Order",
    "Orderrad": "Sales Order Line",
    "Produkt": "Product",
    "Kreditgräns": None,
    "Användare": None,
    "Orderdatum": None,
}
SV_ACRONYMS = [
    ("WWI", "Wide World Importers"),
    ("DSO", "Kundkredittid"),
    ("EAN", "Europeiskt artikelnummer"),
    ("MOMS", "Mervärdesskatt"),
    ("ETA", "Beräknad ankomsttid"),
]
SV_GLOSSARY_RELATIONS = [
    ("IS_A", "Kylvara", "Produkt", None, None, "En kylvara är en sorts produkt."),
    (
        "PART_OF",
        "Orderrad",
        "Försäljningsorder",
        None,
        None,
        "En orderrad är en del av en försäljningsorder.",
    ),
    (
        "PART_OF",
        "Kund",
        "Inköpsgrupp",
        None,
        None,
        "En kund är en del av en inköpsgrupp.",
    ),
    (
        "RELATED_TO",
        "Kund",
        "Försäljningsorder",
        "lägger",
        "one to many",
        "En kund lägger försäljningsorder: en kund lägger många försäljningsorder.",
    ),
    ("IS_A", "Företagskund", "Kund", None, None, "En företagskund är en sorts kund."),
    ("PART_OF", "Stad", "Län", None, None, "En stad är en del av ett län."),
    (
        "PART_OF",
        "Plockvåg",
        "Lastkajstid",
        None,
        None,
        "En plockvåg är en del av en lastkajstid.",
    ),
]
SV_PROCESSES = [
    (
        "Ta emot en försäljningsorder",
        [
            (
                "Säljare",
                "Ordersystemet",
                "Säljaren registrerar ordern i ordersystemet med kunden och "
                "orderdatumet.",
            ),
            (
                "Kreditkontrollant",
                "Ordersystemet",
                "Ordersystemet kontrollerar kundens kreditgräns; en order över den "
                "återstående krediten väntar tills kreditkontrollanten godkänner den.",
            ),
            (
                "Säljare",
                "Ordersystemet",
                "Säljaren lägger till en orderrad per produkt med antal och "
                "styckpris från prislistan.",
            ),
            (
                "Lagerplockare",
                "Lagersystemet",
                "Lagerplockaren plockar varorna och orderns status blir Skickad när "
                "de lämnar lagret.",
            ),
        ],
    ),
    (
        "Hantera en retur",
        [
            (
                "Kundtjänstmedarbetare",
                "CRM",
                "Kundtjänstmedarbetaren registrerar returen i CRM med ordernumret.",
            ),
            (
                "Ekonomiassistent",
                "Ekonomisystemet",
                "Ekonomiassistenten utfärdar en kreditnota i ekonomisystemet.",
            ),
            (
                "Kundtjänstmedarbetare",
                "Ordersystemet",
                "Kundtjänstmedarbetaren sätter orderns status till Avbruten när alla "
                "dess rader är returnerade.",
            ),
        ],
    ),
]
SV_GUIDE_RULES = [
    "En order med status Avbruten räknas inte in i intäkten.",
    "Intäkten räknas på orderdatumet, inte på leveransdatumet.",
    "Styckpriser lagras i amerikanska cent och visas i dollar.",
]
SV_GUIDE_RELATIONS = [
    ("IS_A", "Kreditnota", "Faktura", None, None, "En kreditnota är en sorts faktura."),
    (
        "RELATED_TO",
        "Plockvåg",
        "Kylvara",
        "rymmer",
        "one to many",
        "En plockvåg rymmer kylvaror: en plockvåg rymmer många kylvaror.",
    ),
]

# endregion

NOTICE_TEXT = [
    "Returns policy",
    "Goods may be returned within 30 days of delivery.",
    "A returned order line is refunded at its unit price.",
    "Opened packaging is refunded at half price.",
    "Returer: varor kan returneras inom 30 dagar.",
]


# region PDF


def _pdf_text(value: str) -> bytes:
    raw = value.encode("cp1252")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def page_content(lines: list[tuple[str, int, bool]]) -> bytes:
    """A page's content stream: ``(text, size, bold)`` lines from the top."""
    out = [b"BT"]
    y = _PAGE[1] - _MARGIN
    for text, size, bold in lines:
        y -= int(size * 1.5)
        font = b"/F2" if bold else b"/F1"
        out.append(font + b" %d Tf 1 0 0 1 %d %d Tm (" % (size, _MARGIN, y))
        out[-1] += _pdf_text(text) + b") Tj"
    out.append(b"ET")
    return b"\n".join(out)


def _wrapped(
    text: str, size: int = 11, bold: bool = False
) -> list[tuple[str, int, bool]]:
    return [(line, size, bold) for line in textwrap.wrap(text, 84)] or [
        ("", size, bold)
    ]


class Pdf:
    """A PDF written object by object: Helvetica and Helvetica-Bold in
    WinAnsiEncoding, one content stream per page, optional grey images and a
    flat outline."""

    def __init__(self) -> None:
        self.objects: list[bytes] = []

    def add(self, body: bytes) -> int:
        self.objects.append(body)
        return len(self.objects)

    def stream(self, data: bytes, extra: bytes = b"") -> int:
        return self.add(
            b"<< /Length %d %s>>\nstream\n" % (len(data), extra) + data + b"\nendstream"
        )

    def write(
        self,
        pages: list[bytes],
        images: dict[int, tuple[int, int, bytes]] | None = None,
        outline: list[tuple[str, int]] = (),
    ) -> bytes:
        images = images or {}
        catalog = self.add(b"")
        tree = self.add(b"")
        regular = self.add(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>"
        )
        bold = self.add(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
            b"/Encoding /WinAnsiEncoding >>"
        )
        kids = []
        for number, content in enumerate(pages, start=1):
            xobjects = b""
            if number in images:
                width, height, grey = images[number]
                image = self.stream(
                    zlib.compress(grey, 9),
                    b"/Type /XObject /Subtype /Image /Width %d /Height %d "
                    b"/ColorSpace /DeviceGray /BitsPerComponent 8 "
                    b"/Filter /FlateDecode " % (width, height),
                )
                xobjects = b" /XObject << /Im1 %d 0 R >>" % image
            stream = self.stream(content)
            kids.append(
                self.add(
                    b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] "
                    b"/Resources << /Font << /F1 %d 0 R /F2 %d 0 R >>%s >> "
                    b"/Contents %d 0 R >>"
                    % (tree, *_PAGE, regular, bold, xobjects, stream)
                )
            )
        self.objects[tree - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
            b" ".join(b"%d 0 R" % k for k in kids),
            len(kids),
        )
        outlines = b""
        if outline:
            root = self.add(b"")
            first = len(self.objects) + 1
            items = []
            for index, (title, page) in enumerate(outline):
                links = b"/Parent %d 0 R" % root
                if index:
                    links += b" /Prev %d 0 R" % (first + index - 1)
                if index < len(outline) - 1:
                    links += b" /Next %d 0 R" % (first + index + 1)
                items.append(
                    self.add(
                        b"<< /Title (" + _pdf_text(title) + b") %s "
                        b"/Dest [%d 0 R /Fit] >>" % (links, kids[page - 1])
                    )
                )
            self.objects[root - 1] = (
                b"<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>"
                % (items[0], items[-1], len(items))
            )
            outlines = b" /Outlines %d 0 R /PageMode /UseOutlines" % root
        self.objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R%s >>" % (
            tree,
            outlines,
        )
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(self.objects, start=1):
            offsets.append(out.tell())
            out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
        start = out.tell()
        out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(self.objects) + 1))
        for offset in offsets:
            out.write(b"%010d 00000 n \n" % offset)
        out.write(
            b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(self.objects) + 1, catalog, start)
        )
        return out.getvalue()


def _terms(terms: list[tuple[str, str, str]], synonyms_word: str) -> list:
    lines: list[tuple[str, int, bool]] = []
    for name, definition, synonyms in terms:
        lines += [(name, 11, True)]
        lines += _wrapped(definition)
        if synonyms:
            lines += _wrapped(f"{synonyms_word}: {synonyms}.")
    return lines


def glossary_pdf(language: str = "en") -> bytes:
    """Four pages: terms; acronyms and how the terms relate; more terms and
    a sentence naming the sales tables; the order desk's words."""
    words = WORDS[language]
    english = language == "en"
    terms: list[tuple[str, int, bool]] = [
        (words["glossary"], 16, True),
        ("", 11, False),
        (words["terms"], 13, True),
    ]
    terms += _terms(TERMS if english else SV_TERMS, words["synonyms"])
    acronyms: list[tuple[str, int, bool]] = [(words["acronyms"], 13, True)]
    for name, expansion in ACRONYMS if english else SV_ACRONYMS:
        acronyms += _wrapped(f"{name}: {expansion}.")
    acronyms += [("", 11, False), (words["relate"], 13, True)]
    for *_, statement in GLOSSARY_RELATIONS if english else SV_GLOSSARY_RELATIONS:
        acronyms += _wrapped(statement)
    more: list[tuple[str, int, bool]] = [(words["more"], 13, True)]
    more += _terms(MORE_TERMS if english else SV_MORE_TERMS, words["synonyms"])
    more += [("", 11, False)]
    more += _wrapped(TABLES_SENTENCE if english else SV_TABLES_SENTENCE)
    desk: list[tuple[str, int, bool]] = [(words["desk"], 13, True)]
    desk += _terms(DESK_TERMS if english else SV_DESK_TERMS, words["synonyms"])
    if not english:
        desk += [("", 11, False), (SV_PROSE_HEADING, 13, True)]
        for _, sentence in SV_PROSE:
            desk += _wrapped(sentence)
        desk += _wrapped(SV_LISTED_VALUES[0])
    return Pdf().write(
        [page_content(page) for page in (terms, acronyms, more, desk)],
        outline=[
            (words["terms"], 1),
            (words["acronyms"], 2),
            (words["more"], 3),
            (words["desk"], 4),
        ],
    )


def returns_notice_pdf() -> bytes:
    """Two pages: the first with text, the second a picture of the returns
    policy without a text layer."""
    import pypdfium2 as pdfium

    first = page_content(
        [("Wide World Importers: returns notice", 16, True), ("", 11, False)]
        + _wrapped(
            "This notice sets out how a customer returns goods. The policy "
            "itself is on the next page."
        )
    )
    policy = page_content(
        [(NOTICE_TEXT[0], 16, True), ("", 11, False)]
        + [line for text in NOTICE_TEXT[1:] for line in _wrapped(text, 13)]
    )
    source = pdfium.PdfDocument(Pdf().write([policy]))
    bitmap = source[0].render(scale=1.5, grayscale=True)
    grey = bitmap.to_numpy()
    height, width = grey.shape[:2]
    picture = b"q %d 0 0 %d 0 0 cm /Im1 Do Q" % _PAGE
    return Pdf().write(
        [first, picture],
        images={2: (width, height, grey.reshape(height, width).tobytes())},
    )


# endregion
# region DOCX and XLSX


def _fixed_zip(data: bytes) -> bytes:
    """``data``, a zip, rewritten with every entry and the modified date of
    its core properties at :data:`_FIXED`; openpyxl stamps the time of saving
    there whatever the workbook says."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for info in source.infolist():
            entry = zipfile.ZipInfo(info.filename, date_time=_FIXED.timetuple()[:6])
            entry.compress_type = zipfile.ZIP_DEFLATED
            body = source.read(info.filename)
            if info.filename == "docProps/core.xml":
                body = re.sub(
                    rb"(<dcterms:modified[^>]*>)[^<]*",
                    rb"\g<1>" + _FIXED.strftime("%Y-%m-%dT%H:%M:%SZ").encode(),
                    body,
                )
            target.writestr(entry, body)
    return out.getvalue()


def guide_docx(language: str = "en") -> bytes:
    from docx import Document

    words = WORDS[language]
    english = language == "en"
    processes = PROCESSES if english else SV_PROCESSES
    document = Document()
    document.core_properties.created = _FIXED
    document.core_properties.modified = _FIXED
    document.core_properties.title = words["guide"].split(": ", 1)[1].capitalize()
    document.add_heading(words["guide"], level=0)
    document.add_paragraph(words["guide_intro"])
    for name, steps in processes:
        document.add_heading(name, level=1)
        document.add_paragraph(
            f"{words['roles']}: "
            + ", ".join(sorted({role for role, _, _ in steps}))
            + "."
        )
        for _role, _system, text in steps:
            document.add_paragraph(text, style="List Number")
    document.add_heading(words["rules"], level=1)
    for rule in GUIDE_RULES if english else SV_GUIDE_RULES:
        document.add_paragraph(rule, style="List Bullet")
    document.add_heading(words["relations"], level=1)
    document.add_paragraph(
        " ".join(
            statement
            for *_, statement in (GUIDE_RELATIONS if english else SV_GUIDE_RELATIONS)
        )
    )
    document.add_heading(words["table"], level=1)
    table = document.add_table(rows=1, cols=3)
    for cell, text in zip(table.rows[0].cells, words["header"]):
        cell.text = text
    seen = set()
    for name, steps in processes:
        for role, system, _text in steps:
            if (role, system, name) in seen:
                continue
            seen.add((role, system, name))
            cells = table.add_row().cells
            for cell, text in zip(cells, (role, system, name)):
                cell.text = text
    out = io.BytesIO()
    document.save(out)
    return _fixed_zip(out.getvalue())


def codes_xlsx() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.properties.created = _FIXED
    workbook.properties.modified = _FIXED
    sheets = [
        (
            "Order status",
            ("Code", "Name", "Description", "Counts as revenue"),
            ORDER_STATUSES,
        ),
        ("Customer category", ("Category", "Description"), CUSTOMER_CATEGORIES),
        ("Sales territory", ("Territory", "States"), TERRITORIES),
        ("Stock class", ("Code", "Class", "Description"), STOCK_CLASSES),
        ("Buying group", ("Code", "Name", "Description"), BUYING_GROUPS),
        ("Delivery method", ("Code", "Method"), DELIVERY_METHODS),
        ("Order figures", ("Meaning", "Columns", "Notes"), ORDER_FIGURES),
    ]
    for index, (title, header, rows) in enumerate(sheets):
        sheet = workbook.active if index == 0 else workbook.create_sheet()
        sheet.title = title
        sheet.append(header)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return _fixed_zip(out.getvalue())


# endregion
# region Markdown


def handbook_md() -> str:
    lines = [
        "<!--",
        "SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB",
        "SPDX-License-Identifier: Apache-2.0",
        "-->",
        "",
        "# Wide World Importers sales handbook",
        "",
        "A glossary, a guide to the month-end close and the data dictionary of "
        "the sales tables, in one file.",
        "",
        "## 1. Glossary",
        "",
    ]
    for name, definition, synonyms in HANDBOOK_GLOSSARY:
        lines.append(f"- **{name}**: {definition} {synonyms}.")
    lines += ["", " ".join(statement for *_, statement in HANDBOOK_RELATIONS)]
    lines += ["", " ".join(sentence for _, sentence in HANDBOOK_PROSE)]
    lines += ["", LISTED_VALUES[0]]
    lines += [
        "",
        "## 2. Closing a month",
        "",
        "Roles: " + ", ".join(sorted({role for role, _, _ in CLOSE_STEPS})) + ".",
        "",
    ]
    for number, (_role, _system, text) in enumerate(CLOSE_STEPS, start=1):
        lines.append(f"{number}. {text}")
    lines += ["", "Rules:", ""]
    lines += [f"- {rule}" for rule in HANDBOOK_RULES]
    lines += [
        "",
        "The month's revenue, as the report computes it:",
        "",
        "```sql",
        "SELECT SUM(l.quantity * l.unit_price) / 100 AS revenue",
        "FROM sales_order_lines l",
        "JOIN sales_orders o ON o.order_id = l.order_id",
        "WHERE o.status <> 'Cancelled'",
        "```",
        "",
        "## 3. Data dictionary",
        "",
    ]
    for table, description, columns in DICTIONARY:
        lines += [
            f"### {_dictionary_heading(table)}",
            "",
            description,
            "",
            "| Column | Description |",
            "|---|---|",
        ]
        lines += [f"| `{column}` | {text} |" for column, text in columns]
        lines.append("")
    lines += [
        "## 4. Report figures",
        "",
        "| Figure | Columns | Notes |",
        "|---|---|---|",
    ]
    lines += [f"| {' | '.join(row)} |" for row in REPORT_FIGURES]
    lines += [
        "",
        "## 5. Return reasons",
        "",
        "The reason a customer service agent records for a return:",
        "",
    ]
    lines += [f"- `{code}` = {label}" for code, label in RETURN_REASONS]
    lines += [
        "",
        "## 6. How to read the dictionary",
        "",
        "The order desk marks each column description in its own copy of the "
        "dictionary:",
        "",
        "| Mark | Meaning |",
        "|---|---|",
    ]
    lines += [f"| {mark} | {meaning} |" for mark, meaning in MARKS]
    lines += ["", " ".join(phrase["quote"] for phrase in COLUMN_PHRASES)]
    lines.append("")
    return "\n".join(lines)


def _dictionary_heading(table: str) -> str:
    source = SOURCE_NAMES.get(table)
    return f"{source} - {table}" if source else table


# endregion


# region The labelled items

_EXPECTED_HEADER = """\
# SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
# SPDX-License-Identifier: Apache-2.0
#
# What a correct extraction finds in the wwi example documents, written by
# dev_tools/wwi_documents.py with them: the labelled set HWORKS-3942 P2 and
# HWORKS-3744 measure extraction against, and HWORKS-3949's. `system` names
# the Terms the labelled system has. A document's `terms` are the Terms a
# correct extraction keeps: its own vocabulary, and a generic word only as
# the Term of the system it `matches`; `not_terms` are what it must not make
# a Term of, with the reason; `relationships` the statements of how terms
# relate it keeps and `refused_relationships` those with an end that is no
# Term or that no document defines. Each item's quote occurs in a passage of
# its document once white
# space is normalised, on the page, sheet or under the heading `where` names;
# an item whose origin is scan is on a page without a text layer and occurs
# only in what a vision model reads.
"""

#: Words the relations name without defining them, any reader's words.
UNDEFINED_GENERIC = {
    "Corporate customer",
    "Novelty item",
    "City",
    "State or province",
    "Credit note",
    "Invoice",
    "Pick list",
    "Shipment",
    "Salesperson",
    "Företagskund",
    "Stad",
    "Län",
    "Kreditnota",
    "Faktura",
}
#: Words of the organisation's own that a relation names and no document
#: defines: a relation makes no Term of them.
UNDEFINED_ENDS = {"Dock slot", "Lastkajstid"}
#: Terms defined by their translation alone, or by their own name with
#: its abbreviation: no definition, no Term.
UNDEFINED = {"Dispatch note", "Restorder", "Net sales value"}
GENERIC_WORD = "generic word"
REFUSED_TERM = "a refused term"
UNDEFINED_TERM = "a term no document defines"
NO_DEFINITION = "no definition"
CODE_VALUE = "code value"
COLUMN_GROUP = "column group"


def _relations(
    found: list[tuple], where: dict[str, Any], generic: dict[str, str | None]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The statements of how terms relate a correct extraction keeps, and
    those it refuses, each with the ends that are generic words; an end is
    judged in order, as the extraction does."""
    kept, refused = [], []
    for kind, term, other, name, cardinality, statement in found:
        item: dict[str, Any] = {"type": kind, "from": term, "to": other}
        if name:
            item["name"] = name
            item["cardinality"] = cardinality
        ends = [
            end for end in (term, other) if end in generic or end in UNDEFINED_GENERIC
        ]
        item["generic_ends"] = ends
        why = None
        for end in (term, other):
            if end in UNDEFINED_ENDS:
                why = UNDEFINED_TERM
                break
            if generic.get(end) is not None or end not in ends:
                continue
            why = REFUSED_TERM if end in generic else GENERIC_WORD
            break
        item.update(quote=statement, where=where)
        (kept if why is None else refused).append(
            item if why is None else {**item, "reason": why}
        )
    return kept, refused


def _term(
    entry: tuple[str, str, str],
    where: dict,
    generic: dict[str, str | None],
    foreign: str,
) -> dict[str, Any]:
    """A glossary entry as a correct extraction keeps it: an abbreviation's
    entry named by what it stands for, the abbreviation a synonym; a generic
    word with the Term of the system it matches."""
    name, definition, synonyms = entry
    own, _, translated = synonyms.partition(foreign)
    names = [s.strip() for s in own.strip("; ").split(",") if s.strip()]
    if name.isupper():
        name, _, definition = definition.partition(": ")
        names = [entry[0], *names]
    item: dict[str, Any] = {
        "name": name,
        "definition": definition,
        "synonyms": names,
        "swedish" if foreign == "Swedish: " else "english": [
            s.strip() for s in translated.split(",") if s.strip()
        ],
        "quote": entry[1],
        "where": where,
        "generic": name in generic,
    }
    if name in generic:
        item["matches"] = generic[name]
    elif name in OWN_MATCHES:
        item["matches"] = OWN_MATCHES[name]
    return item


def _prose(name: str, sentence: str, where: dict) -> dict[str, Any]:
    """A term a sentence of prose defines: its definition is the sentence,
    without the emphasis the document writes its name in."""
    return {
        "name": name,
        "definition": sentence.replace("*", ""),
        "synonyms": [],
        "quote": sentence,
        "where": where,
        "generic": False,
    }


def _kept(entries: list, generic: dict[str, str | None]) -> list:
    """The entries that make a Term: no bare abbreviation, identifier,
    generic word no Term has or term defined by its translation alone."""
    return [
        entry
        for entry in entries
        if not (entry[0].isupper() and not entry[2] and "_" not in entry[0])
        and "_" not in entry[0]
        and generic.get(entry[0], "") is not None
        and entry[0] not in UNDEFINED
    ]


def _not_terms(
    entries: list, generic: dict[str, str | None], where: dict
) -> list[dict[str, Any]]:
    """What a correct extraction makes no Term of in a glossary's
    entries, with the reason."""
    out = []
    for name, definition, synonyms in entries:
        more: dict[str, Any] = {}
        if "_" in name:
            reason = "identifier"
        elif name.isupper():
            reason = "abbreviation"
        elif name in generic and generic[name] is None:
            reason = GENERIC_WORD
        elif name in UNDEFINED:
            # As a model lists it: the translation as its definition and
            # among its synonyms.
            reason = NO_DEFINITION
            more = {"definition": definition}
            if synonyms:
                foreign, _, translated = synonyms.partition(": ")
                key = "swedish" if foreign == "Swedish" else "english"
                more[key] = [translated.strip()]
        else:
            continue
        out.append(
            {"name": name, "reason": reason, "quote": definition, "where": where} | more
        )
    return out


def _tables(sentence: str, where: dict) -> list[dict[str, Any]]:
    return [
        {"name": table, "reason": "identifier", "quote": sentence, "where": where}
        for table, *_ in DICTIONARY
    ]


def _process(name: str, steps: list[tuple[str, str, str]], where: dict) -> dict:
    return {
        "name": name,
        "steps": [
            {"order": n, "text": text, "role": role, "system": system, "quote": text}
            for n, (role, system, text) in enumerate(steps, start=1)
        ],
        "where": where,
    }


def _guide(
    language: str, processes: list, rules: list[str], relations: list[tuple]
) -> dict[str, Any]:
    words = WORDS[language]
    generic = GENERIC if language == "en" else SV_GENERIC
    title = words["guide"]
    kept, refused = _relations(
        relations, {"heading": [title, words["relations"]]}, generic
    )
    return {
        "kinds": ["guide"],
        "processes": [
            _process(name, steps, {"heading": [title, name]})
            for name, steps in processes
        ],
        "roles": sorted({role for _, steps in processes for role, _, _ in steps}),
        "systems": sorted({system for _, steps in processes for _, system, _ in steps}),
        "business_rules": [
            {"text": rule, "quote": rule, "where": {"heading": [title, words["rules"]]}}
            for rule in rules
        ],
        "relationships": kept,
        "refused_relationships": refused,
    }


def _glossary(language: str) -> dict[str, Any]:
    english = language == "en"
    words = WORDS[language]
    generic = GENERIC if english else SV_GENERIC
    first = TERMS if english else SV_TERMS
    more = MORE_TERMS if english else SV_MORE_TERMS
    desk = DESK_TERMS if english else SV_DESK_TERMS
    kept, refused = _relations(
        GLOSSARY_RELATIONS if english else SV_GLOSSARY_RELATIONS, {"page": 2}, generic
    )
    acronyms = ACRONYMS if english else SV_ACRONYMS
    terms = [
        _term(entry, {"page": 1}, generic, words["foreign"])
        for entry in _kept(first, generic)
    ] + [
        _term(entry, {"page": page}, generic, words["foreign"])
        for page, entries in ((3, more), (4, desk))
        for entry in _kept(entries, generic)
    ]
    if not english:
        terms += [_prose(name, sentence, {"page": 4}) for name, sentence in SV_PROSE]
    # An acronym that expands to a term's name is one of its synonyms.
    for term in terms:
        for name, expansion in acronyms:
            if expansion.split(",")[0].casefold() == term["name"].casefold():
                if name not in term["synonyms"]:
                    term["synonyms"].append(name)
    return {
        "kinds": ["glossary"],
        "pages": 4,
        "pages_without_text": [],
        "terms": terms,
        "not_terms": _not_terms(first, generic, {"page": 1})
        + _not_terms(more, generic, {"page": 3})
        + _not_terms(desk, generic, {"page": 4})
        + [
            {
                "name": value,
                "reason": "listed value",
                "quote": SV_LISTED_VALUES[0],
                "where": {"page": 4},
            }
            for value in (() if english else SV_LISTED_VALUES[1])
        ]
        + _tables(TABLES_SENTENCE if english else SV_TABLES_SENTENCE, {"page": 3}),
        "acronyms": [
            {
                "name": name,
                "expansion": expansion,
                "quote": f"{name}: {expansion}.",
                "where": {"page": 2},
            }
            for name, expansion in acronyms
        ],
        "relationships": kept,
        "refused_relationships": refused,
    }


def expected() -> dict[str, Any]:
    """The English set's labelled items, by document."""
    handbook = "Wide World Importers sales handbook"
    glossary_heading = {"heading": [handbook, "1. Glossary"]}
    kept, refused = _relations(HANDBOOK_RELATIONS, glossary_heading, GENERIC)
    status = {"sheet": "Order status"}
    category = {"sheet": "Customer category"}
    stock = {"sheet": "Stock class"}
    groups = {"sheet": "Buying group"}
    methods = {"sheet": "Delivery method"}
    figures = {"sheet": "Order figures"}
    reasons = {"heading": [handbook, "5. Return reasons"]}
    reading = {"heading": [handbook, "6. How to read the dictionary"]}
    return {
        "wwi_glossary.pdf": _glossary("en"),
        "wwi_order_guide.docx": _guide("en", PROCESSES, GUIDE_RULES, GUIDE_RELATIONS),
        "wwi_codes.xlsx": {
            "kinds": ["glossary"],
            "terms": [
                {
                    "name": name,
                    "codes": [code],
                    "definition": text,
                    "synonyms": [],
                    "quote": text,
                    "where": stock,
                    "generic": False,
                }
                for code, name, text in STOCK_CLASSES
                if GENERIC.get(name, "") is not None
            ]
            # A row that says no more than its label is a code of the Term
            # its list belongs to.
            + [
                {
                    "name": "Buying group",
                    "codes": [code for code, *_ in BUYING_GROUPS],
                    "definition": None,
                    "synonyms": [],
                    "where": groups,
                    "generic": False,
                }
            ],
            "not_terms": [
                {"name": name, "reason": GENERIC_WORD, "quote": text, "where": status}
                for _, name, text, _ in ORDER_STATUSES
            ]
            + [
                {
                    "name": code,
                    "reason": "code value",
                    "quote": f"| {code} |",
                    "where": where,
                }
                for code, where in [
                    *((code, status) for code, *_ in ORDER_STATUSES),
                    *((code, stock) for code, *_ in STOCK_CLASSES),
                    *((code, groups) for code, *_ in BUYING_GROUPS),
                    *((code, methods) for code, *_ in DELIVERY_METHODS),
                ]
            ]
            # As a model lists them: the label as its definition, with its
            # code.
            + [
                {
                    "name": name,
                    "reason": CODE_VALUE,
                    "quote": f"| {code} | {name} | {text} |",
                    "where": groups,
                    "definition": text,
                    "codes": [code],
                }
                for code, name, text in BUYING_GROUPS
            ]
            + [
                {
                    "name": name,
                    "reason": CODE_VALUE,
                    "quote": f"| {code} | {name} |",
                    "where": methods,
                    "definition": name,
                    "codes": [code],
                }
                for code, name in DELIVERY_METHODS
            ]
            + [
                {
                    "name": label,
                    "reason": COLUMN_GROUP,
                    "quote": f"| {label} | {columns} | {notes} |",
                    "where": figures,
                }
                for label, columns, notes in ORDER_FIGURES
            ]
            + [
                {"name": name, "reason": GENERIC_WORD, "quote": text, "where": category}
                for name, text in CUSTOMER_CATEGORIES
            ]
            + [
                {"name": name, "reason": GENERIC_WORD, "quote": text, "where": stock}
                for _, name, text in STOCK_CLASSES
                if GENERIC.get(name, "") is None
            ]
            + [
                {
                    "name": name,
                    "reason": GENERIC_WORD,
                    "quote": f"| {name} | {states} |",
                    "where": {"sheet": "Sales territory"},
                }
                for name, states in TERRITORIES
            ],
            "business_rules": [
                {
                    "text": f"An order of status {name} "
                    + ("counts" if revenue == "yes" else "does not count")
                    + " as revenue.",
                    "quote": f"| {code} | {name} | {text} | {revenue} |",
                    "where": status,
                }
                for code, name, text, revenue in ORDER_STATUSES
            ],
            "columns": [
                {
                    "table": column.split(".")[0],
                    "column": column.split(".")[1],
                    "description": f"{label}: {notes}" if notes else label,
                    "quote": f"| {label} | {columns} | {notes} |",
                    "where": figures,
                }
                for label, columns, notes in ORDER_FIGURES
                for column in columns.split(", ")
            ],
        },
        "wwi_handbook.md": {
            "kinds": ["glossary", "guide"],
            "terms": [
                _term(entry, glossary_heading, GENERIC, "Swedish: ")
                for entry in _kept(HANDBOOK_GLOSSARY, GENERIC)
            ]
            + [
                _prose(name, sentence, glossary_heading)
                for name, sentence in HANDBOOK_PROSE
            ],
            "not_terms": _not_terms(HANDBOOK_GLOSSARY, GENERIC, glossary_heading)
            + [
                {
                    "name": label,
                    "reason": COLUMN_GROUP,
                    "quote": f"| {label} | {columns} | {notes} |",
                    "where": {"heading": [handbook, "4. Report figures"]},
                }
                for label, columns, notes in REPORT_FIGURES
            ]
            + [
                {
                    "name": code,
                    "reason": CODE_VALUE,
                    "quote": f"`{code}` = {label}",
                    "where": reasons,
                }
                for code, label in RETURN_REASONS
            ]
            # As a model lists them: the row as its definition, with its code.
            + [
                {
                    "name": label,
                    "reason": CODE_VALUE,
                    "quote": f"`{code}` = {label}",
                    "where": reasons,
                    "definition": f"`{code}` = {label}",
                    "codes": [code],
                }
                for code, label in RETURN_REASONS
            ]
            + [
                {
                    "name": value,
                    "reason": "listed value",
                    "quote": LISTED_VALUES[0],
                    "where": glossary_heading,
                }
                for value in LISTED_VALUES[1]
            ]
            + [
                {
                    "name": mark,
                    "reason": "notation label",
                    "quote": f"| {mark} | {meaning} |",
                    "where": reading,
                }
                for mark, meaning in MARKS
            ]
            + [{**phrase, "where": reading} for phrase in COLUMN_PHRASES],
            "relationships": kept,
            "refused_relationships": refused,
            "processes": [
                _process(
                    "Closing a month",
                    CLOSE_STEPS,
                    {"heading": [handbook, "2. Closing a month"]},
                )
            ],
            "roles": sorted({role for role, _, _ in CLOSE_STEPS}),
            "systems": sorted({system for _, system, _ in CLOSE_STEPS}),
            "business_rules": [
                {
                    "text": rule,
                    "quote": rule,
                    "where": {"heading": [handbook, "2. Closing a month"]},
                }
                for rule in HANDBOOK_RULES
            ],
            "tables": [
                {
                    "table": table,
                    "description": description,
                    "quote": description,
                    "where": {
                        "heading": [
                            handbook,
                            "3. Data dictionary",
                            _dictionary_heading(table),
                        ]
                    },
                }
                for table, description, _ in DICTIONARY
            ],
            "columns": [
                {
                    "table": table,
                    "column": column,
                    "description": text,
                    "quote": f"| `{column}` | {text} |",
                    "where": {
                        "heading": [
                            handbook,
                            "3. Data dictionary",
                            _dictionary_heading(table),
                        ]
                    },
                }
                for table, _, columns in DICTIONARY
                for column, text in columns
            ],
        },
        "wwi_returns_notice.pdf": {
            "kinds": ["guide"],
            "pages": 2,
            "pages_without_text": [2],
            "business_rules": [
                {"text": text, "quote": text, "origin": "scan", "where": {"page": 2}}
                for text in NOTICE_TEXT[1:4]
            ],
        },
    }


def expected_sv() -> dict[str, Any]:
    """The Swedish set's labelled items, by document."""
    return {
        "wwi_ordlista.pdf": _glossary("sv"),
        "wwi_orderguide.docx": _guide(
            "sv", SV_PROCESSES, SV_GUIDE_RULES, SV_GUIDE_RELATIONS
        ),
    }


class _Plain(yaml.SafeDumper):
    """Writes a place every item shares in full, not as an alias."""

    def ignore_aliases(self, data: Any) -> bool:
        return True


def _labelled(language: str, documents: dict[str, Any]) -> str:
    described = {term: text for term, (_, text, _) in zip(SYSTEM_TERMS, DICTIONARY)}
    system = {
        "terms": [
            {"name": name, "description": described[name]}
            | ({"synonyms": SYSTEM_SYNONYMS[name]} if name in SYSTEM_SYNONYMS else {})
            for name in SYSTEM_TERMS
        ]
    }
    return _EXPECTED_HEADER + yaml.dump(
        {"language": language, "system": system, "documents": documents},
        Dumper=_Plain,
        sort_keys=False,
        allow_unicode=True,
        width=88,
    )


# endregion


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "wwi_glossary.pdf").write_bytes(glossary_pdf())
    (OUTPUT / "wwi_order_guide.docx").write_bytes(guide_docx())
    (OUTPUT / "wwi_codes.xlsx").write_bytes(codes_xlsx())
    (OUTPUT / "wwi_handbook.md").write_text(handbook_md(), encoding="utf-8")
    (OUTPUT / "wwi_returns_notice.pdf").write_bytes(returns_notice_pdf())
    (OUTPUT / "expected.yaml").write_text(_labelled("en", expected()), encoding="utf-8")
    OUTPUT_SV.mkdir(parents=True, exist_ok=True)
    (OUTPUT_SV / "wwi_ordlista.pdf").write_bytes(glossary_pdf("sv"))
    (OUTPUT_SV / "wwi_orderguide.docx").write_bytes(guide_docx("sv"))
    (OUTPUT_SV / "expected.yaml").write_text(
        _labelled("sv", expected_sv()), encoding="utf-8"
    )
    for folder in (OUTPUT, OUTPUT_SV):
        for path in sorted(folder.iterdir()):
            print(f"{path.relative_to(ROOT)}: {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
