-- DemoShop: a small database with the problems PolyVigil is built to find.
-- Runs once against a fresh test SQL Server (the quick start does it for you):
--   sqlcmd -S <server> -U sa -P <sa password> -C -v MONITOR_PASSWORD="<password>" -i setup.sql
-- Never run it against a production server: it creates a database and a login.

SET NOCOUNT ON;
GO

-- 1. Read-only monitoring login (same grants as FIRST_DEPLOYMENT.md, SQL Server 2022 model).
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'polyvigil_monitor')
    CREATE LOGIN [polyvigil_monitor] WITH PASSWORD = '$(MONITOR_PASSWORD)', CHECK_POLICY = OFF;
ELSE
    ALTER LOGIN [polyvigil_monitor] WITH PASSWORD = '$(MONITOR_PASSWORD)';
GRANT VIEW SERVER STATE TO [polyvigil_monitor];
GRANT VIEW SERVER PERFORMANCE STATE TO [polyvigil_monitor];
GRANT VIEW ANY DATABASE TO [polyvigil_monitor];
GRANT CONNECT ANY DATABASE TO [polyvigil_monitor];
GRANT VIEW ANY DEFINITION TO [polyvigil_monitor];
GO
USE msdb;
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'polyvigil_monitor')
    CREATE USER [polyvigil_monitor] FOR LOGIN [polyvigil_monitor];
GRANT VIEW DATABASE STATE TO [polyvigil_monitor];
GRANT VIEW DATABASE PERFORMANCE STATE TO [polyvigil_monitor];
ALTER ROLE [db_datareader] ADD MEMBER [polyvigil_monitor];
GO

-- 2. The demo database.
USE master;
IF DB_ID('DemoShop') IS NULL CREATE DATABASE DemoShop;
GO
ALTER DATABASE DemoShop SET RECOVERY FULL;   -- with no log backup: "log backup is stale"
GO
USE DemoShop;
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'polyvigil_monitor')
    CREATE USER [polyvigil_monitor] FOR LOGIN [polyvigil_monitor];
GRANT VIEW DATABASE STATE TO [polyvigil_monitor];
GRANT VIEW DATABASE PERFORMANCE STATE TO [polyvigil_monitor];
GO
GO

-- Heap (no clustered index), customer code stored as VARCHAR.
CREATE TABLE dbo.Customers (
    CustomerId   INT          NOT NULL,
    CustomerCode VARCHAR(20)  NOT NULL,
    Name         NVARCHAR(100) NOT NULL,
    Email        NVARCHAR(200) NOT NULL,
    City         NVARCHAR(60) NOT NULL,
    CreatedAt    DATETIME2    NOT NULL
);
ALTER TABLE dbo.Customers ADD CONSTRAINT PK_Customers PRIMARY KEY NONCLUSTERED (CustomerId);

-- Random GUID clustered key: fragments quickly.
CREATE TABLE dbo.Orders (
    OrderId     UNIQUEIDENTIFIER NOT NULL DEFAULT NEWID(),
    CustomerId  INT          NOT NULL,
    OrderDate   DATETIME2    NOT NULL,
    Status      VARCHAR(20)  NOT NULL,
    Total       DECIMAL(12,2) NOT NULL,
    Notes       NVARCHAR(400) NULL,
    CONSTRAINT PK_Orders PRIMARY KEY CLUSTERED (OrderId)
);
-- Foreign key with no supporting index on Orders.CustomerId.
ALTER TABLE dbo.Orders ADD CONSTRAINT FK_Orders_Customers FOREIGN KEY (CustomerId) REFERENCES dbo.Customers (CustomerId);

CREATE TABLE dbo.OrderLines (
    OrderLineId INT IDENTITY PRIMARY KEY,
    OrderId     UNIQUEIDENTIFIER NOT NULL,
    Sku         VARCHAR(30)  NOT NULL,
    Qty         INT          NOT NULL,
    Price       DECIMAL(12,2) NOT NULL
);
-- Two indexes with the same key columns.
CREATE INDEX IX_OrderLines_Sku ON dbo.OrderLines (Sku);
CREATE INDEX IX_OrderLines_Sku_Copy ON dbo.OrderLines (Sku);
GO

-- 50,000 customers, 150,000 orders, 300,000 order lines.
;WITH n AS (SELECT TOP (50000) ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) AS i
            FROM sys.all_objects a CROSS JOIN sys.all_objects b)
INSERT dbo.Customers (CustomerId, CustomerCode, Name, Email, City, CreatedAt)
SELECT i, CONCAT('C', RIGHT(CONCAT('000000', i), 6)), CONCAT(N'Customer ', i),
       CONCAT(N'customer', i, N'@example.com'),
       CHOOSE(1 + i % 5, N'Springfield', N'Riverside', N'Fairview', N'Lakeside', N'Hillcrest'),
       DATEADD(DAY, -(i % 1500), SYSUTCDATETIME())
FROM n;

;WITH n AS (SELECT TOP (150000) ROW_NUMBER() OVER (ORDER BY (SELECT NULL)) AS i
            FROM sys.all_objects a CROSS JOIN sys.all_objects b)
INSERT dbo.Orders (CustomerId, OrderDate, Status, Total, Notes)
SELECT 1 + (i * 7919) % 50000, DATEADD(MINUTE, -i * 7, SYSUTCDATETIME()),
       CHOOSE(1 + i % 4, 'NEW', 'PAID', 'SHIPPED', 'CANCELLED'),
       CAST(10 + (i % 990) AS DECIMAL(12,2)), REPLICATE(N'x', i % 300)
FROM n;

INSERT dbo.OrderLines (OrderId, Sku, Qty, Price)
SELECT o.OrderId, CONCAT('SKU-', ABS(CHECKSUM(o.OrderId)) % 2000), 1 + v.n, 9.99
FROM dbo.Orders o CROSS JOIN (VALUES (0), (1)) v(n);
GO

-- Constraint added WITH NOCHECK: SQL Server marks it "not trusted".
ALTER TABLE dbo.Orders WITH NOCHECK ADD CONSTRAINT CK_Orders_Total CHECK (Total >= 0);
GO

-- Scalar function used in a WHERE clause (row-by-row, blocks parallelism).
CREATE OR ALTER FUNCTION dbo.fn_OrderYear (@d DATETIME2) RETURNS INT AS BEGIN RETURN YEAR(@d); END;
GO

-- Procedure the workload calls: cursor + SELECT *.
CREATE OR ALTER PROCEDURE dbo.usp_CustomerReport @City NVARCHAR(60) AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @id INT, @total DECIMAL(12,2) = 0;
    DECLARE c CURSOR LOCAL FAST_FORWARD FOR SELECT CustomerId FROM dbo.Customers WHERE City = @City;
    OPEN c; FETCH NEXT FROM c INTO @id;
    WHILE @@FETCH_STATUS = 0 AND @total < 100000
    BEGIN
        SELECT @total += ISNULL(SUM(Total), 0) FROM dbo.Orders WHERE CustomerId = @id;
        FETCH NEXT FROM c INTO @id;
    END
    CLOSE c; DEALLOCATE c;
    SELECT * FROM dbo.Customers WHERE City = @City;
END;
GO

-- Never-called procedure (shows up as "unused" once the server has been up 7 days).
CREATE OR ALTER PROCEDURE dbo.usp_LegacyExport AS SELECT * FROM dbo.Orders;
GO
PRINT 'DemoShop ready';
