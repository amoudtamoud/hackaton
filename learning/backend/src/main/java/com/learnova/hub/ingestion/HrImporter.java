package com.learnova.hub.ingestion;

import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import org.apache.poi.ss.usermodel.Cell;
import org.apache.poi.ss.usermodel.Row;
import org.apache.poi.ss.usermodel.Sheet;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.*;

/**
 * Imports the <code>KLx360_Employee…xlsx</code> workbook into <code>person</code>.
 * §4 HR findings — enforces: Email KLx unique + filled, single K/X code per person,
 * blank BU = Unresolved (keep Other BU separate).
 */
@Service
public class HrImporter {

  private final PersonRepository persons;
  private final JdbcTemplate jdbc;

  public HrImporter(PersonRepository persons, JdbcTemplate jdbc) {
    this.persons = persons;
    this.jdbc = jdbc;
  }

  public ImportRun.Summary importFile(Path hrXlsx) throws IOException {
    ImportRun run = ImportRun.start(jdbc, hrXlsx.getFileName().toString());
    try (XlsxReader rdr = new XlsxReader(hrXlsx)) {
      Sheet s = rdr.sheet(0);
      Map<String,Integer> idx = headerIndex(s);
      int blank = 0;
      for (int r = 1; r <= s.getLastRowNum(); r++) {
        Row row = s.getRow(r);
        if (rdr.isBlank(row)) {
          blank++;
          continue;
        }
        run.countRow();
        String emailLearnova = norm(cell(row, idx, "Email K Lx", rdr));
        if (emailLearnova.isEmpty()) {
          run.rejectRow();
          run.error("hr.missing.email_learnova", "Row has no Email K Lx", r+1, null);
          continue;
        }
        String internal = norm(cell(row, idx, "Internal KLx", rdr));
        String external = norm(cell(row, idx, "External KLx", rdr));
        if (!internal.isEmpty() && !external.isEmpty()) {
          run.warn("hr.both_codes", "Person has both Internal and External KLx; preferring Internal",
              r+1, Map.of("int", internal, "ext", external));
        }
        String code = !internal.isEmpty() ? internal : external;
        if (code.isEmpty()) {
          run.rejectRow();
          run.error("hr.missing.code", "Row has no KLx code", r+1, null);
          continue;
        }
        String bu     = norm(cell(row, idx, "Business Unit", rdr));
        String otherBu= norm(cell(row, idx, "Other BU", rdr));
        boolean isActive = Boolean.parseBoolean(norm(cell(row, idx, "Is Active", rdr)));

        PersonRow p = new PersonRow(
            0,
            code,
            norm(cell(row, idx, "Full Name", rdr)),
            emailLearnova.toLowerCase(Locale.ROOT),
            nullIfBlank(cell(row, idx, "Email", rdr)),
            nullIfBlank(cell(row, idx, "Client Email", rdr)),
            norm(cell(row, idx, "Employee Type", rdr)),
            bu.isEmpty() ? null : bu,
            otherBu.isEmpty() ? null : otherBu,
            nullIfBlank(cell(row, idx, "Role", rdr)),
            nullIfBlank(cell(row, idx, "Job Title", rdr)),
            nullIfBlank(cell(row, idx, "Gender", rdr)),
            date(row, idx, "Date Of Birth", rdr),
            date(row, idx, "Entry Date", rdr),
            date(row, idx, "Internalization Date", rdr),
            date(row, idx, "Leave Date", rdr),
            nullIfBlank(cell(row, idx, "Manager Email", rdr)),
            isActive, r+1
        );
        long id = persons.upsert(p);
        // Professional context for recommendations: as recorded, never inferred.
        jdbc.update("""
            INSERT INTO person_profile(person_id, profile, seniority, hard_skills, soft_skills, team)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT (person_id) DO UPDATE SET profile = EXCLUDED.profile,
              seniority = EXCLUDED.seniority, hard_skills = EXCLUDED.hard_skills,
              soft_skills = EXCLUDED.soft_skills, team = EXCLUDED.team
            """, id, nullIfBlank(cell(row, idx, "Profile", rdr)),
            nullIfBlank(cell(row, idx, "Seniority", rdr)),
            nullIfBlank(cell(row, idx, "Hard Skills", rdr)),
            nullIfBlank(cell(row, idx, "Soft Skills", rdr)),
            nullIfBlank(cell(row, idx, "Team", rdr)));
        run.importRow();
      }
      if (blank > 0) {
        run.info("hr.blank_rows", "Formatted rows without any value were skipped", null,
            Map.of("rows", blank));
      }
      return run.finish();
    }
  }

  private static Map<String,Integer> headerIndex(Sheet s) {
    Row r = s.getRow(0);
    Map<String,Integer> idx = new HashMap<>();
    for (int c = 0; c < r.getLastCellNum(); c++) {
      Cell cell = r.getCell(c);
      if (cell != null && cell.getCellType() != org.apache.poi.ss.usermodel.CellType.BLANK) {
        idx.put(cell.getStringCellValue().trim(), c);
      }
    }
    return idx;
  }

  private static String cell(Row r, Map<String,Integer> idx, String name, XlsxReader rdr) {
    Integer c = idx.get(name);
    if (c == null) return "";
    return rdr.str(r.getCell(c));
  }

  private static LocalDate date(Row r, Map<String,Integer> idx, String name, XlsxReader rdr) {
    Integer c = idx.get(name);
    if (c == null) return null;
    return rdr.date(r.getCell(c));
  }

  private static String norm(String s) { return s == null ? "" : s.trim(); }
  private static String nullIfBlank(String s) { String n = norm(s); return n.isEmpty() ? null : n; }
}
