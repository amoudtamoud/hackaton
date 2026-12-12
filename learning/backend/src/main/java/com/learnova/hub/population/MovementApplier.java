package com.learnova.hub.population;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.ingestion.CsvReader;
import com.learnova.hub.ingestion.ImportRun;
import com.learnova.hub.ingestion.Values;
import java.io.IOException;
import java.nio.file.Path;
import java.sql.Date;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.apache.commons.csv.CSVRecord;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * Applies {@code Employee_Movements.csv} (§5.2): each movement whose EffectiveDate is on or
 * before the reference date sets the HR fields of its AfterJSON on the person identified by
 * EmployeeEmailBefore, or creates the person for a new joiner.
 *
 * <p>Initialization imports the HR register first, which restores the state before movements.
 * The after-values are absolute, so applying them again then reproduces exactly one application;
 * {@code movement_applied} records each MovementID once.
 */
@Service
public class MovementApplier {
  public static final String FILE = "Employee_Movements.csv";

  // AfterJSON key → person column. Codes, booleans and dates are handled separately.
  private static final Map<String, String> TEXT = Map.of(
      "Full Name", "full_name",
      "Employee Type", "employee_type",
      "Business Unit", "business_unit",
      "Other BU", "other_bu",
      "Role", "role",
      "Job Title", "job_title",
      "Gender", "gender");
  private static final Map<String, String> EMAILS = Map.of(
      "Email K Lx", "email_learnova", "Email", "email", "Client Email", "client_email",
      "Manager Email", "manager_email");
  private static final Map<String, String> DATES = Map.of(
      "Entry Date", "entry_date", "Internalization Date", "internalization_date",
      "Leave Date", "leave_date", "Date Of Birth", "born_on");

  private final JdbcTemplate jdbc;
  private final PersonRepository persons;
  private final ReferenceDateProvider refs;
  private final ObjectMapper json = new ObjectMapper();

  public MovementApplier(JdbcTemplate jdbc, PersonRepository persons, ReferenceDateProvider refs) {
    this.jdbc = jdbc;
    this.persons = persons;
    this.refs = refs;
  }

  public ImportRun.Summary apply(Path movementsCsv) throws IOException {
    LocalDate ref = refs.referenceDate();
    ImportRun run = ImportRun.start(jdbc, FILE);
    try (CsvReader rdr = new CsvReader(movementsCsv, ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.countRow();
        String id = Values.text(r, "MovementID");
        LocalDate effective = Values.isoDate(Values.text(r, "EffectiveDate"));
        String scenario = Values.text(r, "Scenario");
        if (id == null || effective == null || scenario == null) {
          run.rejectRow();
          run.error("movement.incomplete", "MovementID, Scenario or EffectiveDate is missing", row, null);
          continue;
        }
        if (effective.isAfter(ref)) {
          run.excludeRow();
          run.info("movement.after_reference_date", "Not applied before its effective date", row,
              Map.of("movementId", id, "effectiveDate", effective.toString()));
          continue;
        }
        JsonNode after;
        try {
          after = json.readTree(Optional.ofNullable(Values.text(r, "AfterJSON")).orElse("{}"));
        } catch (IOException ex) {
          run.rejectRow();
          run.error("movement.bad_json", "AfterJSON is not valid JSON", row, Map.of("movementId", id));
          continue;
        }
        Long personId = applyOne(run, row, id, scenario,
            Values.email(Values.text(r, "EmployeeEmailBefore")), after);
        jdbc.update("""
            INSERT INTO movement_applied(movement_id, effective_date, scenario, person_id,
              code_before)
            VALUES (?,?,?,?,?)
            ON CONFLICT (movement_id) DO UPDATE SET person_id = EXCLUDED.person_id,
              code_before = EXCLUDED.code_before
            """, id, Date.valueOf(effective), scenario, personId,
            codeBefore(Values.text(r, "BeforeJSON")));
        if (personId != null) run.importRow(); else run.unresolveRow();
      }
    }
    return run.finish();
  }

  /** The code a movement replaces, if its BeforeJSON gives one. */
  private String codeBefore(String beforeJson) {
    try {
      JsonNode before = json.readTree(beforeJson == null ? "{}" : beforeJson);
      String code = Optional.ofNullable(before.path("Internal KLx").textValue())
          .orElse(before.path("External KLx").textValue());
      return code == null || code.isBlank() ? null : code.trim();
    } catch (IOException e) {
      return null;
    }
  }

  private Long applyOne(ImportRun run, int row, String id, String scenario, String emailBefore,
                           JsonNode after) {
    Long personId;
    if ("new joiner".equalsIgnoreCase(scenario)) {
      personId = createJoiner(run, row, id, after);
    } else {
      personId = emailBefore == null ? null
          : persons.findByEmail(emailBefore).map(PersonRow::id).orElse(null);
      if (personId == null) {
        run.warn("movement.person_not_found", "EmployeeEmailBefore matches no current person", row,
            Map.of("movementId", id));
      }
    }
    if (personId == null) return null;
    List<String> ignored = new ArrayList<>();
    for (Iterator<String> it = after.fieldNames(); it.hasNext(); ) {
      String key = it.next();
      JsonNode value = after.get(key);
      String text = value.isNull() ? null : value.asText().trim();
      if (text != null && text.isEmpty()) text = null;
      if (TEXT.containsKey(key)) {
        set(TEXT.get(key), text, personId);
      } else if (EMAILS.containsKey(key)) {
        String email = Values.email(text);
        if ("email_learnova".equals(EMAILS.get(key))) {
          if (email == null) continue; // The register requires one.
          if (emailBefore != null && !email.equals(emailBefore)) alias(personId, emailBefore);
        }
        set(EMAILS.get(key), email, personId);
      } else if (DATES.containsKey(key)) {
        set(DATES.get(key), Values.sql(Values.isoDate(text)), personId);
      } else if ("Is Active".equals(key)) {
        if (value.isBoolean()) set("is_active", value.asBoolean(), personId);
      } else if ("Internal KLx".equals(key) || "External KLx".equals(key)) {
        if (text != null) set("learnova_code", text, personId);
      } else {
        ignored.add(key);
      }
    }
    if (!ignored.isEmpty()) {
      run.info("movement.fields_not_stored", "Fields without a column in the register", row,
          Map.of("movementId", id, "fields", ignored));
    }
    return personId;
  }

  private Long createJoiner(ImportRun run, int row, String id, JsonNode after) {
    String code = Optional.ofNullable(after.path("Internal KLx").textValue())
        .orElse(after.path("External KLx").textValue());
    String email = Values.email(after.path("Email K Lx").textValue());
    String name = after.path("Full Name").textValue();
    if (code == null || email == null || name == null) {
      run.error("movement.joiner_incomplete", "A new joiner needs a code, an email and a name", row,
          Map.of("movementId", id));
      return null;
    }
    Optional<PersonRow> byEmail = persons.findByEmail(email);
    if (byEmail.isPresent() && !code.equals(byEmail.get().learnovaCode())) {
      run.error("movement.joiner_conflict", "The joiner's email belongs to another person", row,
          Map.of("movementId", id));
      return null;
    }
    jdbc.update("""
        INSERT INTO person(learnova_code, full_name, email_learnova, is_active) VALUES (?,?,?,TRUE)
        ON CONFLICT (learnova_code) DO NOTHING
        """, code, name, email);
    return persons.findByCode(code).map(PersonRow::id).orElse(null);
  }

  private void set(String column, Object value, long personId) {
    // Column names come from the constant maps above, never from the file.
    jdbc.update("UPDATE person SET " + column + " = ? WHERE id = ?", value, personId);
  }

  private void alias(long personId, String email) {
    jdbc.update("INSERT INTO email_alias(person_id, email, source) VALUES (?,?,'movement')"
        + " ON CONFLICT (email, source) DO NOTHING", personId, email);
  }
}
