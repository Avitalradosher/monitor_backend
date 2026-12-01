SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID(N'dbo.CK_SessionSchedules_Duration', N'C') IS NOT NULL
BEGIN
    ALTER TABLE dbo.SessionSchedules DROP CONSTRAINT CK_SessionSchedules_Duration;
END;

ALTER TABLE dbo.SessionSchedules WITH CHECK
    ADD CONSTRAINT CK_SessionSchedules_Duration CHECK (DurationMinutes IN (2, 5, 7));

COMMIT TRANSACTION;
GO
