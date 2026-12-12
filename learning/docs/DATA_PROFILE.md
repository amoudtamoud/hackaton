# DATA_PROFILE.md — Input file profile (generated)

Reference folder: `data/input/` — 20 files.

## `20261118_Extract_IFCAM - Copia.csv`
- size: 1863783 bytes
- format: CSV; BOM=True; delim=`;`; CRLF=True
- records: 3870; cols: 44
- headers: `['ExternalId', 'Employee code', 'ID', 'Last Name', 'First name', 'Date of Job entry - UTC Date', 'Date archivage', 'PresenceWitness', 'Eligibility', 'Email address', 'Contrat', 'Poste', 'Domaine', 'Str. niv 3', 'Str. niv 4', 'Str. niv 5', 'Str. niv 6', 'Str. niv 7', 'Manager', 'N+2', 'Code', 'Grouping code', 'Formation', 'Version', 'Learning mode', 'Import Name', 'ExternalId (Import code)', 'Session', 'Session créée par', "Modalité d'inscription", 'Start of registration', 'End of registration', 'Nbre mails', 'Success', 'Date de la première complétude', 'Meilleur score %', '1er succès', 'Progression %', '1ère complétude', 'Temps passé (min)', 'Durée estimée (en minutes)', 'Nbre accès', 'Dernier accès', "Nbre d'inscriptions"]`
- top blank cols: [('Contrat', 3870), ('Str. niv 4', 3870), ('Str. niv 5', 3870), ('Str. niv 6', 3870), ('Str. niv 7', 3870)]

## `Certifications.csv`
- size: 15271 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 60; cols: 11
- headers: `['CertificationID', 'EmployeeEmail', 'Name', 'Issuer', 'ObtainedDate', 'ExpirationDate', 'RoleRelevant', 'ValidationState', 'EvidenceReference', 'CostEUR', 'Provenance']`
- top blank cols: [('CertificationID', 0), ('EmployeeEmail', 0), ('Name', 0), ('Issuer', 0), ('ObtainedDate', 0)]

## `DetailsColonnes_FichierFluxAnnuaireIFCAM.xlsx`
- size: 7041 bytes
- sheet `Utilisateurs`: 7 data rows, 29 cols
  - headers: `['', 'ExternalId', 'Login', 'LastName', 'FirstName', 'Mail', 'Import_DomainExternalId', 'Structures.Structure.ExternalId', 'Import_CodeProfils', 'Prefix', 'PositionTitle', 'JobStartedOn#', 'Category', 'ManagerExternalId#', 'Code', 'PasswordClear!', 'Gender', 'BornOn', 'DomainStartedOn#', 'StartedOn#', 'FinishedOn#', 'Language!', 'OptionalField1', 'OptionalField2', 'OptionalField3', 'OptionalField4#', 'OptionalEnumField4#', 'OptionalField5', 'ImportName']`

## `Employee_Contract_History.csv`
- size: 104742 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 321; cols: 36
- headers: `['PersonReference', 'SourceRow', 'Full Name', 'Short Name', 'Employee Type', 'Internal KLx', 'External KLx', 'Organization', 'Business Unit', 'Other BU', 'Team', 'Other Team', 'Email', 'Email K Lx', 'Client Email', 'Profile', 'Seniority', 'Entry Date', 'Internalization Date', 'Leave Date', 'Windows', 'Role', 'Manager', 'Manager Email', 'French Speaker', 'English Speaker', 'Portuguese Speaker', 'Date Of Birth', 'Gender', 'Nationality', 'Hard Skills', 'Soft Skills', 'Job Title', 'Commentary', 'Is Active', 'Is Invited']`
- top blank cols: [('Email', 321), ('Client Email', 321), ('Windows', 321), ('Nationality', 321), ('Hard Skills', 321)]

## `Employee_Movements.csv`
- size: 3093 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 9; cols: 8
- headers: `['MovementID', 'Scenario', 'EffectiveDate', 'EmployeeEmailBefore', 'EmployeeExternalIDBefore', 'BeforeJSON', 'AfterJSON', 'Provenance']`
- top blank cols: [('EmployeeEmailBefore', 1), ('EmployeeExternalIDBefore', 1), ('MovementID', 0), ('Scenario', 0), ('EffectiveDate', 0)]

## `IFCAM_PIFOR_Training_List_2026.xlsx`
- size: 5510 bytes
- sheet `IFCAM PIFOR List`: 9 data rows, 3 cols
  - headers: `['KLx Int or Ext', 'Trainings groups target', 'PIFOR training list to fullfil "annuaire"']`

## `KLx360_Employee_ 18 Nov 2026 15_15.xlsx`
- size: 423834 bytes
- sheet `Sheet1`: 2681 data rows, 34 cols
  - headers: `['Full Name', 'Short Name', 'Employee Type', 'Internal KLx', 'External KLx', 'Organization', 'Business Unit', 'Other BU', 'Team', 'Other Team', 'Email', 'Email K Lx', 'Client Email', 'Profile', 'Seniority', 'Entry Date', 'Internalization Date', 'Leave Date', 'Windows', 'Role', 'Manager', 'Manager Email', 'French Speaker', 'English Speaker', 'Portuguese Speaker', 'Date Of Birth', 'Gender', 'Nationality', 'Hard Skills', 'Soft Skills']`

## `Learning_Path_Assignments.csv`
- size: 2527 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 30; cols: 6
- headers: `['PathAssignmentID', 'EmployeeEmail', 'PathID', 'AssignedDate', 'TargetDate', 'Provenance']`
- top blank cols: [('PathAssignmentID', 0), ('EmployeeEmail', 0), ('PathID', 0), ('AssignedDate', 0), ('TargetDate', 0)]

## `Learning_Paths.csv`
- size: 367 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 5; cols: 6
- headers: `['PathID', 'PathName', 'ModuleID', 'CourseID', 'Mandatory', 'Sequence']`
- top blank cols: [('PathID', 0), ('PathName', 0), ('ModuleID', 0), ('CourseID', 0), ('Mandatory', 0)]

## `LinkedIn_LearnerDetail_30Sep2026-31Oct2026.csv`
- size: 175544 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 603; cols: 19
- headers: `['Name', 'Email', 'Unique User ID', 'Content Name', 'Content Provider', 'Content Type', 'Content ID', 'Hours Viewed (LinkedIn Learning and Organization Content Only)', 'Percent Completed', 'Started (PST/PDT)', 'Last Viewed During Time Range (PST/PDT)', 'Completed At (PST/PDT)', 'Total Assessments', 'Number of Assessments Completed', 'Skills', 'Course Name (LinkedIn Videos Only)', 'Course ID (LinkedIn Videos Only)', 'Groups (At Time Of Engagement)', 'Groups (Current Membership)']`
- top blank cols: [('Course Name (LinkedIn Videos Only)', 603), ('Course ID (LinkedIn Videos Only)', 603), ('Hours Viewed (LinkedIn Learning and Organization Content Only)', 262), ('Total Assessments', 262), ('Number of Assessments Completed', 262)]

## `PIFOR_Course_Mapping.csv`
- size: 1294 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 13; cols: 5
- headers: `['PIFORCode', 'CourseID', 'ProviderContentID', 'InitialDeadlineDays', 'Provenance']`
- top blank cols: [('PIFORCode', 0), ('CourseID', 0), ('ProviderContentID', 0), ('InitialDeadlineDays', 0), ('Provenance', 0)]

## `Platform_Access.csv`
- size: 8015 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 100; cols: 6
- headers: `['AccessID', 'EmployeeEmail', 'Provider', 'State', 'RenewalDate', 'Provenance']`
- top blank cols: [('RenewalDate', 25), ('AccessID', 0), ('EmployeeEmail', 0), ('Provider', 0), ('State', 0)]

## `Pluralsight_CourseSummary_202610.csv`
- size: 21077 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 67; cols: 19
- headers: `['AccountName', 'TeamName', 'FirstName', 'LastName', 'Email', 'Note', 'StartDate', 'ContentType', 'ContentId', 'ContentName', 'ContentDuration', 'LastViewDate', 'Year', 'Month', 'TotalHours', 'CompletionPercentage', 'Subjects', 'UserType', 'RoleType']`
- top blank cols: [('Note', 67), ('TeamName', 5), ('AccountName', 0), ('FirstName', 0), ('LastName', 0)]

## `Referencial_IFCAM_Structure_2026.xlsx`
- size: 5414 bytes
- sheet `Sheet1`: 19 data rows, 2 cols
  - headers: `['BU KLx 360', 'Structure Name']`

## `Supplementary_Learning_Activity.csv`
- size: 28860 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 190; cols: 11
- headers: `['ActivityID', 'EmployeeEmail', 'Provider', 'ProviderContentID', 'CourseID', 'ProgressPercent', 'CompletionDate', 'ActivityDate', 'Hours', 'Provenance', 'RequestID']`
- top blank cols: [('RequestID', 150), ('CompletionDate', 124), ('ActivityID', 0), ('EmployeeEmail', 0), ('Provider', 0)]

## `Training_Approvals.csv`
- size: 8772 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 160; cols: 7
- headers: `['ApprovalID', 'RequestID', 'Sequence', 'Role', 'Decision', 'DecisionDate', 'Provenance']`
- top blank cols: [('ApprovalID', 0), ('RequestID', 0), ('Sequence', 0), ('Role', 0), ('Decision', 0)]

## `Training_Assignments.csv`
- size: 26356 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 300; cols: 7
- headers: `['AssignmentID', 'EmployeeEmail', 'CourseID', 'Type', 'AssignedDate', 'TargetDate', 'Provenance']`
- top blank cols: [('TargetDate', 200), ('AssignmentID', 0), ('EmployeeEmail', 0), ('CourseID', 0), ('Type', 0)]

## `Training_Catalogue.csv`
- size: 79775 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 385; cols: 10
- headers: `['CourseID', 'Provider', 'ProviderContentID', 'Title', 'Category', 'DurationHours', 'CostEUR', 'Active', 'ExternalURL', 'URLProvenance']`
- top blank cols: [('DurationHours', 286), ('CourseID', 0), ('Provider', 0), ('ProviderContentID', 0), ('Title', 0)]

## `Training_Requests.csv`
- size: 13010 bytes
- format: CSV; BOM=True; delim=`,`; CRLF=True
- records: 100; cols: 9
- headers: `['RequestID', 'EmployeeEmail', 'CourseID', 'RequestDate', 'CostEUR', 'Currency', 'State', 'Justification', 'Provenance']`
- top blank cols: [('RequestID', 0), ('EmployeeEmail', 0), ('CourseID', 0), ('RequestDate', 0), ('CostEUR', 0)]

## `generic_KLx_AC_PIFOR_20261106.csv`
- size: 283458 bytes
- format: CSV; BOM=True; delim=`;`; CRLF=True
- records: 1155; cols: 27
- headers: `['ExternalID', 'Login', 'LastName', 'FirstName', 'Email', 'Import_DomainExternalId', 'Structures.Structure.ExternalId', 'Import_CodeProfils', 'Prefix', 'PositionTitle', 'JobStartedOn', 'Category', 'ManagerExternalId', 'Code', 'PasswordClear!', 'Gender', 'BornOn', 'DomainStartedOn', 'StartedOn', 'FinishedOn', 'Language!', 'OptionalField1', 'OptionalField2', 'OptionalField3', 'OptionalField4#', 'OptionalEnumField42', '']`
- top blank cols: [('PasswordClear!', 1155), ('DomainStartedOn', 1155), ('StartedOn', 1155), ('FinishedOn', 1155), ('OptionalField1', 1155)]
