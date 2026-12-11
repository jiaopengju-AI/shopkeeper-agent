INSERT INTO dim_date (date_id, year, quarter, month, day) VALUES
  (20260330, 2026, 'Q1', 3, 30),
  (20260331, 2026, 'Q1', 3, 31),
  (20260401, 2026, 'Q2', 4, 1),
  (20260402, 2026, 'Q2', 4, 2);

INSERT INTO fact_order
  (order_id, customer_id, product_id, date_id, region_id, order_quantity, order_amount)
VALUES
  ('EVAL-Q1-1', 'C001', 'P001', 20260330, 'R001', 2, 100),
  ('EVAL-Q1-2', 'C001', 'P002', 20260331, 'R001', 1, 50),
  ('EVAL-Q1-3', 'C002', 'P001', 20260331, 'R002', 3, 90),
  ('EVAL-Q1-4', 'C003', 'P001', 20260331, 'R005', 1, 60),
  ('EVAL-Q2-1', 'C001', 'P001', 20260401, 'R001', 1, 30),
  ('EVAL-Q2-2', 'C004', 'P003', 20260401, 'R001', 1, 40),
  ('EVAL-Q2-3', 'C004', 'P005', 20260402, 'R002', 2, 200);
