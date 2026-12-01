SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF COL_LENGTH(N'dbo.Assessments', N'MeasurementsJson') IS NULL
BEGIN
    ALTER TABLE dbo.Assessments ADD MeasurementsJson NVARCHAR(MAX) NULL
        CONSTRAINT CK_Assessments_MeasurementsJson CHECK (ISJSON(MeasurementsJson) = 1);
END;

IF COL_LENGTH(N'dbo.Sessions', N'MeasurementsJson') IS NULL
BEGIN
    ALTER TABLE dbo.Sessions ADD MeasurementsJson NVARCHAR(MAX) NULL
        CONSTRAINT CK_Sessions_MeasurementsJson CHECK (ISJSON(MeasurementsJson) = 1);
END;

COMMIT TRANSACTION;
GO
