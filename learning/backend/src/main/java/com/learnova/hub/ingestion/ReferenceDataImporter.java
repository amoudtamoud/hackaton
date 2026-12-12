package com.learnova.hub.ingestion;

import java.io.IOException;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import org.apache.commons.csv.CSVRecord;
import org.apache.poi.ss.usermodel.Row;
import org.apache.poi.ss.usermodel.Sheet;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * Reference data that the other imports depend on: supported business units, PIFOR target
 * groups and course mappings, the training catalogue and learning paths. Every import is an
 * upsert on the identifier of the source, so it can be repeated.
 */
@Service
public class ReferenceDataImporter {
  public static final String STRUCTURE = "Referencial_IFCAM_Structure_2026.xlsx";
  public static final String PIFOR_LIST = "IFCAM_PIFOR_Training_List_2026.xlsx";
  public static final String PIFOR_MAPPING = "PIFOR_Course_Mapping.csv";
  public static final String CATALOGUE = "Training_Catalogue.csv";
  public static final String PATHS = "Learning_Paths.csv";

  private final JdbcTemplate jdbc;

  public ReferenceDataImporter(JdbcTemplate jdbc) {
    this.jdbc = jdbc;
  }

  /** BU of the HR register → IFCAM structure. Defines the supported business units (§5.4). */
  public ImportRun.Summary importStructure(Path dir) throws IOException {
    ImportRun run = ImportRun.start(jdbc, STRUCTURE);
    try (XlsxReader rdr = new XlsxReader(dir.resolve(STRUCTURE))) {
      Sheet s = rdr.sheet(0);
      for (int r = 1; r <= s.getLastRowNum(); r++) {
        Row row = s.getRow(r);
        if (rdr.isBlank(row)) continue;
        run.sourceRows++;
        String bu = rdr.str(row.getCell(0)).trim();
        String structure = rdr.str(row.getCell(1)).trim();
        if (bu.isEmpty() || structure.isEmpty()) {
          run.rejected++;
          run.error("structure.incomplete", "Business unit or structure is missing", r + 1, null);
          continue;
        }
        jdbc.update("""
            INSERT INTO bu_structure(bu, structure_name, source_row) VALUES (?,?,?)
            ON CONFLICT (bu) DO UPDATE SET structure_name = EXCLUDED.structure_name,
              source_row = EXCLUDED.source_row
            """, bu, structure, r + 1);
        run.imported++;
      }
    }
    return run.finish();
  }

  /** Target group → PIFOR codes (§5.5): trimmed, deduplicated and sorted. */
  public ImportRun.Summary importPiforList(Path dir) throws IOException {
    ImportRun run = ImportRun.start(jdbc, PIFOR_LIST);
    Set<String> groups = new HashSet<>(
        jdbc.queryForList("SELECT target_group FROM pifor_rule", String.class));
    try (XlsxReader rdr = new XlsxReader(dir.resolve(PIFOR_LIST))) {
      Sheet s = rdr.sheet(0);
      for (int r = 1; r <= s.getLastRowNum(); r++) {
        Row row = s.getRow(r);
        if (rdr.isBlank(row)) continue;
        run.sourceRows++;
        String group = rdr.str(row.getCell(1)).trim();
        TreeSet<String> codes = new TreeSet<>();
        for (String token : rdr.str(row.getCell(2)).split("\\|")) {
          if (!token.isBlank()) codes.add(token.trim());
        }
        if (group.isEmpty() || codes.isEmpty()) {
          run.rejected++;
          run.error("pifor.list.incomplete", "Target group or codes are missing", r + 1, null);
          continue;
        }
        if (!groups.contains(group)) {
          run.unresolved++;
          run.warn("pifor.list.unknown_group", "No PIFOR rule targets this group", r + 1,
              Map.of("targetGroup", group));
        }
        for (String code : codes) {
          jdbc.update("INSERT INTO pifor_group_code(target_group, code) VALUES (?,?)"
              + " ON CONFLICT DO NOTHING", group, code);
        }
        run.imported++;
      }
    }
    return run.finish();
  }

  public ImportRun.Summary importCatalogue(Path dir) throws IOException {
    ImportRun run = ImportRun.start(jdbc, CATALOGUE);
    try (CsvReader rdr = new CsvReader(dir.resolve(CATALOGUE), ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.sourceRows++;
        String id = Values.text(r, "CourseID");
        String title = Values.text(r, "Title");
        if (id == null || title == null) {
          run.rejected++;
          run.error("catalogue.incomplete", "Course identifier or title is missing", row, null);
          continue;
        }
        Boolean active = Values.bool(Values.text(r, "Active"));
        String provider = Values.text(r, "Provider");
        String url = Values.text(r, "ExternalURL");
        if (Boolean.TRUE.equals(active) && (provider == null || url == null)) {
          run.warn("catalogue.active_without_provider_or_url",
              "An active course needs a provider and a URL", row, Map.of("courseId", id));
        }
        jdbc.update("""
            INSERT INTO course(course_id, title, category, provider, provider_content_id, url,
              duration_hours, cost_eur, active, url_provenance, source_file, source_row)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT (course_id) DO UPDATE SET title = EXCLUDED.title,
              category = EXCLUDED.category, provider = EXCLUDED.provider,
              provider_content_id = EXCLUDED.provider_content_id, url = EXCLUDED.url,
              duration_hours = EXCLUDED.duration_hours, cost_eur = EXCLUDED.cost_eur,
              active = EXCLUDED.active, url_provenance = EXCLUDED.url_provenance,
              source_file = EXCLUDED.source_file, source_row = EXCLUDED.source_row
            """,
            id, title, Values.text(r, "Category"), provider, Values.text(r, "ProviderContentID"),
            url, Values.decimal(Values.text(r, "DurationHours")),
            Values.decimal(Values.text(r, "CostEUR")), active == null || active,
            Values.text(r, "URLProvenance"), CATALOGUE, row);
        run.imported++;
      }
    }
    return run.finish();
  }

  /** PIFOR code → catalogue course. Codes without a course create no obligation. */
  public ImportRun.Summary importPiforMapping(Path dir) throws IOException {
    ImportRun run = ImportRun.start(jdbc, PIFOR_MAPPING);
    Set<String> courses = new HashSet<>(jdbc.queryForList("SELECT course_id FROM course", String.class));
    try (CsvReader rdr = new CsvReader(dir.resolve(PIFOR_MAPPING), ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.sourceRows++;
        String code = Values.text(r, "PIFORCode");
        String course = Values.text(r, "CourseID");
        if (code == null || course == null) {
          run.rejected++;
          run.error("pifor.mapping.incomplete", "PIFOR code or course is missing", row, null);
          continue;
        }
        if (!courses.contains(course)) {
          run.unresolved++;
          run.warn("pifor.mapping.unknown_course", "The course is not in the catalogue", row,
              Map.of("piforCode", code, "courseId", course));
        }
        Integer days = null;
        String rawDays = Values.text(r, "InitialDeadlineDays");
        try {
          days = rawDays == null ? null : Integer.valueOf(rawDays);
        } catch (NumberFormatException e) {
          run.warn("pifor.mapping.invalid_days", "Invalid initial deadline; default used", row,
              Map.of("value", rawDays));
        }
        jdbc.update("""
            INSERT INTO pifor_course_mapping(pifor_code, course_id, provider_content_id,
              initial_deadline_days, provenance, source_row)
            VALUES (?,?,?,COALESCE(?, 30),?,?)
            ON CONFLICT (pifor_code) DO UPDATE SET course_id = EXCLUDED.course_id,
              provider_content_id = EXCLUDED.provider_content_id,
              initial_deadline_days = EXCLUDED.initial_deadline_days,
              provenance = EXCLUDED.provenance, source_row = EXCLUDED.source_row
            """, code, course, Values.text(r, "ProviderContentID"), days,
            Values.text(r, "Provenance"), row);
        run.imported++;
      }
    }
    List<String> unmapped = jdbc.queryForList("""
        SELECT DISTINCT code FROM pifor_group_code
        WHERE code NOT IN (SELECT pifor_code FROM pifor_course_mapping) ORDER BY code
        """, String.class);
    for (String code : unmapped) {
      run.warn("pifor.code.unmapped", "A PIFOR code of a target group has no course; it creates"
          + " no obligation", null, Map.of("piforCode", code));
    }
    return run.finish();
  }

  public ImportRun.Summary importPaths(Path dir) throws IOException {
    ImportRun run = ImportRun.start(jdbc, PATHS);
    Set<String> courses = new HashSet<>(jdbc.queryForList("SELECT course_id FROM course", String.class));
    try (CsvReader rdr = new CsvReader(dir.resolve(PATHS), ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.sourceRows++;
        String path = Values.text(r, "PathID");
        String module = Values.text(r, "ModuleID");
        String course = Values.text(r, "CourseID");
        Boolean mandatory = Values.bool(Values.text(r, "Mandatory"));
        if (path == null || module == null || course == null || mandatory == null) {
          run.rejected++;
          run.error("path.incomplete", "Path, module, course or mandatory flag is missing", row, null);
          continue;
        }
        if (!courses.contains(course)) {
          run.unresolved++;
          run.warn("path.unknown_course", "The module's course is not in the catalogue", row,
              Map.of("courseId", course));
        }
        String name = Values.text(r, "PathName");
        jdbc.update("""
            INSERT INTO learning_path(path_id, name) VALUES (?,?)
            ON CONFLICT (path_id) DO UPDATE SET name = EXCLUDED.name
            """, path, name == null ? path : name);
        String sequence = Values.text(r, "Sequence");
        jdbc.update("""
            INSERT INTO path_module(path_id, module_id, course_id, mandatory, sequence,
              source_file, source_row)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT (path_id, module_id) DO UPDATE SET course_id = EXCLUDED.course_id,
              mandatory = EXCLUDED.mandatory, sequence = EXCLUDED.sequence,
              source_file = EXCLUDED.source_file, source_row = EXCLUDED.source_row
            """, path, module, course, mandatory,
            sequence == null ? null : Integer.valueOf(sequence), PATHS, row);
        run.imported++;
      }
    }
    return run.finish();
  }
}
