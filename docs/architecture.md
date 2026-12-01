# ארכיטקטורת הבקאנד · Heart Monitor

אפליקציית Flutter פונה ליישום Flask יחיד שמוגדר לפריסה ב־Azure App Service. השרת מעבד הקלטות דופק ושומר את נתוני המחקר ב־Azure SQL.

```mermaid
flowchart TD
    Flutter["Flutter"] --> Flask["server.py · Flask"]
    Flask --> Health["GET / ו־/health"]
    Flask --> Upload["POST /process_video · video_route.py"]
    Flask --> Data["/data/* · experiment_routes.py"]

    Upload --> Service["video_service.py · תיאום עיבוד המדידה"]
    Service --> Frames["video_edit.py · פענוח וידאו וחילוץ PPG במעבר אחד"]
    Service --> Timing["session_timing.py · חלון הספירה וחותמות זמן"]
    Service --> Pulse["filter_and_peaks.py · סינון, זיהוי פעימות ומדדי דופק"]
    Service --> Quality["ppg_quality/ · סיווג איכות ההקלטה לפי חלונות"]
    Quality --> Model["models/ppg_quality_both.pt · משקולות PyTorch"]

    Data --> Admin["/research-admin/activate · אימות סיסמה בשרת"]
    Admin --> Study
    Data --> Forms["/research-questionnaires · טיוטות והגשה"]
    Forms --> DB
    Data --> Study["experiment_service.py · משתתפים, הערכות, אימונים והתקדמות"]
    Study --> DB["db.py · חיבורים וטרנזקציות"]
    DB --> SQL["Azure SQL"]
```

- **מדידת דופק** — נתיב ה־HTTP מנהל את הקובץ הזמני ואת תשובת ה־JSON. שירות העיבוד קורא את מדגם העוצמה מכל פריים, מיישם את חלון הספירה, מחשב מדדי דופק ומסווג את איכות ההקלטה. הנתיב מנקה את הקובץ גם במקרה של שגיאה.
- **נתוני המחקר** — ה־Blueprint בודק את הגדרת מסד הנתונים ומטפל בקלט ובשגיאות HTTP. השירות מיישם את כללי המחקר ומריץ שאילתות דרך `db.py`. המיגרציות נמצאות תחת `sql/`.

בעת יצירת משתתף הבקאנד מקצה קבוצה אקראית ושומר את ההקצאה ב־`Participants.Condition`. הפעלת מצב מנהל מסמנת את אותה רשומה ב־`IsResearchAdmin`. נתוני ההערכות והאימונים נשמרים דרך הנתיבים הרגילים.

הערכה ואימון PPG שהושלמו שומרים את הציונים ואת המדידות התקינות יחד בטרנזקציה אחת. האות והפיקים נשמרים כמערך JSON ברשומת השלב.
