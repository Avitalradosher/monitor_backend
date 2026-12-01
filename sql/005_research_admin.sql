IF COL_LENGTH('dbo.Participants', 'IsResearchAdmin') IS NULL
BEGIN
    ALTER TABLE dbo.Participants
        ADD IsResearchAdmin BIT NOT NULL
            CONSTRAINT DF_Participants_IsResearchAdmin DEFAULT (0);
END
GO
