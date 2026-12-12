package com.learnova.hub.compliance;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.ifcam.PiforResolver;
import com.learnova.hub.parameter.ParameterService;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.*;

/**
 * Builds the list of obligations per §5.7:
 *  - PIFOR obligations for every active person with supported BU, even without enrolment.
 *  - Plus mandatory assignments.
 *  - Merge duplicates (person, course) → earliest target date.
 */
@Service
public class ObligationBuilder {

  private final JdbcTemplate jdbc;
  private final PersonRepository persons;
  private final PiforResolver pifor;
  private final ParameterService params;
  private final ReferenceDateProvider refs;

  public ObligationBuilder(JdbcTemplate jdbc, PersonRepository persons, PiforResolver pifor,
                           ParameterService params, ReferenceDateProvider refs) {
    this.jdbc = jdbc; this.persons = persons; this.pifor = pifor;
    this.params = params; this.refs = refs;
  }

  public List<Obligation> buildAll() {
    LocalDate ref = refs.referenceDate();
    int defaultDays = params.getInt("initial_deadline_days", 30);
    BuDirectory bus = BuDirectory.load(jdbc);
    // PIFOR code → catalogue course and its initial deadline. Unmapped codes create nothing.
    Map<String,String> courseOf = new HashMap<>();
    Map<String,Integer> daysOf = new HashMap<>();
    Map<String,Integer> mappingRow = new HashMap<>();
    jdbc.query("SELECT pifor_code, course_id, initial_deadline_days, source_row"
        + " FROM pifor_course_mapping", rs -> {
          courseOf.put(rs.getString(1), rs.getString(2));
          daysOf.put(rs.getString(1), (Integer) rs.getObject(3));
          mappingRow.put(rs.getString(1), (Integer) rs.getObject(4));
        });
    Map<String,Double> durations = new HashMap<>();
    jdbc.query("SELECT course_id, duration_hours FROM course", rs -> {
      java.math.BigDecimal d = rs.getBigDecimal(2);
      durations.put(rs.getString(1), d == null ? null : d.doubleValue());
    });
    Map<String,LocalDate> registrationEnd = earliestIfcamRegistrationEnds();

    Map<String,Obligation> result = new LinkedHashMap<>();
    // 1. PIFOR obligations of active people with a supported primary BU, even without enrolment.
    for (PersonRow p : persons.active()) {
      if (!p.isActiveOn(ref)) continue;
      String bu = bus.canonical(p.businessUnit());
      if (!bus.isSupported(bu)) continue;                  // Unresolved — no PIFOR obligations
      String list = pifor.resolveForPerson(p.withBusinessUnit(bu));
      if (list.isBlank()) continue;
      LocalDate base = p.internalizationDate() != null ? p.internalizationDate() : p.entryDate();
      for (String code : list.split("\\|")) {
        String courseId = courseOf.get(code);
        if (courseId == null) continue;
        String key = p.id() + "|" + courseId;
        LocalDate due = registrationEnd.get(key);
        if (due == null && base != null) {
          Integer days = daysOf.get(code);
          due = base.plusDays(days == null ? defaultDays : days);
        }
        Obligation existing = result.get(key);
        Obligation o = new Obligation(p.id(), p.emailLearnova(), courseId, due, durations.get(courseId),
            "PIFOR", "PIFOR_Course_Mapping.csv", mappingRow.get(code), code);
        if (existing == null || olderDue(due, existing.targetDate())) result.put(key, o);
      }
    }
    // 2. Mandatory assignments. Recommendations and voluntary ones are never obligations.
    jdbc.query("""
        SELECT a.person_id, a.course_id, a.target_date, p.email_learnova, a.source_file, a.source_row,
          a.assignment_uid
        FROM assignment a
        JOIN person p ON p.id = a.person_id
        WHERE a.mandatory = TRUE AND a.status = 'Active' AND p.is_active = TRUE
        ORDER BY a.person_id, a.course_id, a.target_date, a.assignment_uid
        """,
        rs -> {
          long pid = rs.getLong(1);
          String cid = rs.getString(2);
          java.sql.Date td = rs.getDate(3);
          String key = pid + "|" + cid;
          LocalDate ld = td == null ? null : td.toLocalDate();
          Obligation existing = result.get(key);
          // Assignments created in the application have no source file.
          String file = rs.getString(5) == null ? "assignment" : rs.getString(5);
          Obligation o = new Obligation(pid, rs.getString(4), cid, ld, durations.get(cid),
              "Mandatory", file, (Integer) rs.getObject(6), rs.getString(7));
          if (existing == null || olderDue(ld, existing.targetDate())) result.put(key, o);
        });
    return List.copyOf(result.values());
  }

  /** §5.7: earliest valid IFCAM End of registration, by person and course. */
  private Map<String,LocalDate> earliestIfcamRegistrationEnds() {
    Map<String,LocalDate> out = new HashMap<>();
    jdbc.query("""
        SELECT person_id, course_id, MIN(registration_end) FROM learning_activity
        WHERE source = 'IFCAM' AND person_id IS NOT NULL AND course_id IS NOT NULL
          AND registration_end IS NOT NULL
        GROUP BY person_id, course_id
        """, rs -> {
          out.put(rs.getLong(1) + "|" + rs.getString(2), rs.getDate(3).toLocalDate());
        });
    return out;
  }

  private boolean olderDue(LocalDate a, LocalDate b) {
    if (a == null) return false;
    if (b == null) return true;
    return a.isBefore(b);
  }
}
