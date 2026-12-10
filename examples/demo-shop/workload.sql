-- One round of DemoShop's "application traffic": each statement carries a classic anti-pattern.
-- The quick start runs this every 20 seconds (examples/demo-shop/workload.sh).
USE DemoShop;
SET NOCOUNT ON;

-- Missing index on Orders.CustomerId + SELECT * + NOLOCK hint.
SELECT * FROM dbo.Orders WITH (NOLOCK) WHERE CustomerId = 4242;

-- Leading wildcard LIKE: can never seek.
SELECT CustomerId, Name FROM dbo.Customers WHERE Email LIKE N'%42@example.com';

-- Function on the column (non-sargable) + scalar UDF in the predicate.
SELECT COUNT(*) FROM dbo.Orders WHERE dbo.fn_OrderYear(OrderDate) = YEAR(SYSUTCDATETIME());
SELECT SUM(Total) FROM dbo.Orders WHERE CONVERT(DATE, OrderDate) = CONVERT(DATE, DATEADD(DAY, -3, SYSUTCDATETIME()));

-- Implicit conversion: VARCHAR column compared with an NVARCHAR value.
SELECT Name FROM dbo.Customers WHERE CustomerCode = N'C004242';

-- Big sort + aggregate (memory grant, possible tempdb spill on a small server).
SELECT TOP (20) CustomerId, SUM(Total) AS Spent, COUNT(*) AS Orders
FROM dbo.Orders GROUP BY CustomerId ORDER BY Spent DESC;

-- Cursor-based procedure.
EXEC dbo.usp_CustomerReport @City = N'Lakeside';

-- Ad-hoc, unparameterised SQL: a new plan per literal ("ad-hoc storm").
DECLARE @i INT = 0, @sql NVARCHAR(400);
WHILE @i < 8
BEGIN
    SET @sql = N'SELECT OrderId, Total FROM dbo.Orders WHERE CustomerId = ' + CAST(ABS(CHECKSUM(NEWID())) % 50000 + 1 AS NVARCHAR(10));
    EXEC (@sql);
    SET @i += 1;
END;

-- Keep fragmenting the GUID-keyed table.
INSERT dbo.Orders (CustomerId, OrderDate, Status, Total)
SELECT TOP (500) CustomerId, SYSUTCDATETIME(), 'NEW', 25 FROM dbo.Customers ORDER BY NEWID();
