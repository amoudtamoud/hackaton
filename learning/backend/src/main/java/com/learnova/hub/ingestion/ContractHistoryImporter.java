package com.learnova.hub.ingestion;

import java.io.IOException;
import java.nio.file.Path;
import java.util.Map;
import org.apache.commons.csv.CSVRecord;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * {@code Employee_Contract_History.csv}: earlier contracts of current people. It never adds to the
 * headcount (§5.2). Its emails become historical aliases of the person named by PersonReference,
 * the only source of such aliases besides movements (§5.3).
 */
@Service
public class ContractHistoryImporter {
  public static final String FILE = "Employee_Contract_History.csv";

  private final JdbcTemplate jdbc;

  public ContractHistoryImporter(JdbcTemplate jdbc) {
    this.jdbc = jdbc;
  }

  public ImportRun.Summary importFile(Path dir) throws IOException {
    ImportRun run = ImportRun.start(jdbc, FILE);
    // Current HR emails only: an alias must never resolve through another alias.
    IdentityIndex current = IdentityIndex.load(jdbc, false);
    try (CsvReader rdr = new CsvReader(dir.resolve(FILE), ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.sourceRows++;
        String reference = Values.email(Values.text(r, "PersonReference"));
        if (reference == null) {
          run.rejected++;
          run.error("history.missing_reference", "Row has no PersonReference", row, null);
          continue;
        }
        IdentityIndex.Match match = current.resolve(reference);
        if (match.resolution() != IdentityIndex.Resolution.MATCHED) {
          run.unresolved++;
          run.warn("history.reference_" + match.resolution().name().toLowerCase(),
              "PersonReference does not identify exactly one current person", row,
              Map.of("personReference", reference));
        }
        String emailLearnova = Values.email(Values.text(r, "Email K Lx"));
        String sourceRow = Values.text(r, "SourceRow");
        jdbc.update("""
            INSERT INTO person_history(source_file, source_row, person_reference, hr_source_row,
              person_id, resolution, full_name, employee_type, internal_code, external_code,
              email_learnova, business_unit, entry_date, internalization_date, leave_date, is_active)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT (source_file, source_row) DO UPDATE SET
              person_reference = EXCLUDED.person_reference, hr_source_row = EXCLUDED.hr_source_row,
              person_id = EXCLUDED.person_id, resolution = EXCLUDED.resolution,
              full_name = EXCLUDED.full_name, employee_type = EXCLUDED.employee_type,
              internal_code = EXCLUDED.internal_code, external_code = EXCLUDED.external_code,
              email_learnova = EXCLUDED.email_learnova, business_unit = EXCLUDED.business_unit,
              entry_date = EXCLUDED.entry_date,
              internalization_date = EXCLUDED.internalization_date,
              leave_date = EXCLUDED.leave_date, is_active = EXCLUDED.is_active
            """,
            FILE, row, reference, sourceRow == null ? null : Integer.valueOf(sourceRow),
            match.personId(), match.resolution().name(), Values.text(r, "Full Name"),
            Values.text(r, "Employee Type"), Values.text(r, "Internal KLx"),
            Values.text(r, "External KLx"), emailLearnova, Values.text(r, "Business Unit"),
            Values.sql(Values.isoDate(Values.text(r, "Entry Date"))),
            Values.sql(Values.isoDate(Values.text(r, "Internalization Date"))),
            Values.sql(Values.isoDate(Values.text(r, "Leave Date"))),
            Values.bool(Values.text(r, "Is Active")));
        run.imported++;
        if (match.resolution() == IdentityIndex.Resolution.MATCHED) {
          for (String column : new String[] {"Email K Lx", "Email", "Client Email"}) {
            addAlias(run, row, match.personId(), Values.email(Values.text(r, column)), current);
          }
        }
      }
    }
    return run.finish();
  }

  private void addAlias(ImportRun run, int row, long personId, String email, IdentityIndex current) {
    if (email == null) return;
    IdentityIndex.Match owner = current.resolve(email);
    if (owner.resolution() == IdentityIndex.Resolution.MATCHED) {
      if (owner.personId() != personId) {
        // The email belongs to someone else today: it must not become this person's alias.
        run.warn("history.alias_conflict", "A historical email is another person's current email",
            row, Map.of("email", email));
      }
      return;
    }
    jdbc.update("INSERT INTO email_alias(person_id, email, source) VALUES (?,?,'history')"
        + " ON CONFLICT (email, source) DO NOTHING", personId, email);
    Long existing = jdbc.queryForObject(
        "SELECT person_id FROM email_alias WHERE email = ? AND source = 'history'", Long.class, email);
    if (existing != null && existing != personId) {
      run.warn("history.alias_conflict", "A historical email refers to two people", row,
          Map.of("email", email));
    }
  }
}
