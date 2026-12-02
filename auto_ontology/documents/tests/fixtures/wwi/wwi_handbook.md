<!--
SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
SPDX-License-Identifier: Apache-2.0
-->

# Wide World Importers sales handbook

A glossary, a guide to the month-end close and the data dictionary of the sales tables, in one file.

## 1. Glossary

- **Backorder**: An order line that waits for stock. Swedish: restorder.
- **Price list**: The unit price of every product, valid from a date. Swedish: prislista.
- **Month end**: The last calendar day of a month, when revenue is reported. Swedish: månadsskifte.
- **Pick wave**: A batch of sales orders the warehouse picks together; a new wave starts every two hours. Swedish: plockvåg.
- **Frog floor**: The stock on hand, `stock_on_hand`, below which chiller stock is ordered again. Swedish: grodgolv.

A backorder is a kind of order line. A state or province is part of a sales territory. A product appears on order lines: one product appears on many order lines. A pick wave groups sales orders: one pick wave groups many sales orders.

A **frog pallet** is a pallet that carries chiller stock only and is loaded last. **Blue lanes** are the picking aisles next to the loading dock.

A backorder can be supplier-held, customs-held or dock-split.

## 2. Closing a month

Roles: Finance clerk, Sales manager.

1. The finance clerk exports the month's invoices.
2. The finance clerk compares the invoiced orders with the shipped orders of the month.
3. The sales manager approves the month's revenue report.

Rules:

- A month is closed on the third working day of the next month.
- sales_order_lines joins sales_orders on order_id.

The month's revenue, as the report computes it:

```sql
SELECT SUM(l.quantity * l.unit_price) / 100 AS revenue
FROM sales_order_lines l
JOIN sales_orders o ON o.order_id = l.order_id
WHERE o.status <> 'Cancelled'
```

## 3. Data dictionary

### sales_orders

One row per sales order: who ordered, when, who sold it and its status.

| Column | Description |
|---|---|
| `order_id` | The order's number, unique per order. |
| `customer_id` | The customer who placed the order. |
| `order_date` | The day the order was taken. |
| `salesperson` | The salesperson who took the order. |
| `status` | Delivered, Shipped or Cancelled. |

### sales_order_lines

One row per product on a sales order.

| Column | Description |
|---|---|
| `order_line_id` | The line's number, unique per line. |
| `order_id` | The order the line belongs to. |
| `product_id` | The product ordered. |
| `quantity` | Units ordered. |
| `unit_price` | Price of one unit in US cents when the order was taken. |

### sales_customers

One row per customer.

| Column | Description |
|---|---|
| `customer_id` | The customer's number. |
| `name` | The customer's trading name. |
| `category` | The customer category, such as Gift Store. |
| `city_id` | The city of the customer's main shop. |
| `credit_limit` | The customer's credit limit in US cents. |
| `account_opened` | The day the customer's account was opened. |

### STOCK_ITEMS - sales_products

One row per product the company sells.

| Column | Description |
|---|---|
| `product_id` | The product's number. |
| `name` | The product's name. |
| `category` | Novelty, Toys, Mugs, Packaging or Clothing. |
| `unit_price` | The list price of one unit in US cents. |
| `stock_on_hand` | Units in the warehouse now. |

## 4. Report figures

| Figure | Columns | Notes |
|---|---|---|
| Shelf value | `STOCK_ITEMS.unit_price`, `STOCK_ITEMS.stock_on_hand` | The list price times the units in the warehouse. |
| Range split | `STOCK_ITEMS.category` | One line of the report per category. |

## 5. Return reasons

The reason a customer service agent records for a return:

- `DM` = Damaged in transit
- `WI` = Wrong item sent

## 6. How to read the dictionary

The order desk marks each column description in its own copy of the dictionary:

| Mark | Meaning |
|---|---|
| Desk-checked | The description was confirmed against the order system. |
| Name-guessed | The description was taken from the column's name and is not confirmed. |
| Cross-table | The column means the same in every sales table. |

Amounts in `unit_price` and `credit_limit` are US cents. `sales_customers.credit_limit` is the **agreed credit ceiling** of a customer. Quantities are counted in units, never in cases.
