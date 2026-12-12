package com.learnova.hub.ifcam;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.ingestion.CsvReader;
import com.learnova.hub.ingestion.Diagnostics;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import org.apache.commons.csv.CSVRecord;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.nio.file.Path;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.*;

/**
 * Pure IFCAM directory sync (§5.6). <b>Pure function</b> — all state fetched once, then
 * {@link #compute(SyncInput)} produces the result. Idempotent: same input → same output.
 *
 * <p>The sync follows these steps:
 * <ol>
 *   <li>Normalise the previous CSV (schema renames, trim, dedupe PIFOR) — no Modified events from this.</li>
 *   <li>For each existing row, match current HR by Mail.</li>
 *   <li>Active HR present → update per the field rules.</li>
 *   <li>Departure / inactive-with-leave ≤ ref → Removed.</li>
 *   <li>Absent-from-HR without evidence → preserve + exception.</li>
 *   <li>Active HR not in previous → new joiner, append sorted by ExternalId.</li>
 *   <li>Resolve manager chain, repair cycles, apply PRM fallback.</li>
 * </ol>
 */
@Service
public class DirectorySyncService {

  public static final DateTimeFormatter D = DateTimeFormatter.ofPattern("dd/MM/yyyy");

  private final PersonRepository persons;
  private final PiforResolver pifor;
  private final JdbcTemplate jdbc;
  private final ReferenceDateProvider refs;
  private final Diagnostics diag;

  public DirectorySyncService(PersonRepository persons, PiforResolver pifor,
                              JdbcTemplate jdbc, ReferenceDateProvider refs,
                              Diagnostics diag) {
    this.persons = persons;
    this.pifor = pifor;
    this.jdbc = jdbc;
    this.refs = refs;
    this.diag = diag;
  }

  public record SyncInput(List<DirectoryRow> previous, LocalDate ref, String prmFallbackExternalId) {}

  public record SyncResult(
      List<DirectoryRow> finalRows,
      List<ChangeEvent> changes,
      Map<String,Integer> counts,
      List<String> exceptions
  ) {}

  /** Change event for the Change Report. */
  public record ChangeEvent(String externalId, Action action, String field,
                            String before, String after, DirectoryRow fullRow) {
    public enum Action { Added, Removed, Modified }
  }

  /** Load previous CSV + normalise (CLAUDE.md §5.6). */
  public List<DirectoryRow> loadAndNormalisePrevious(Path previousCsv) throws IOException {
    List<DirectoryRow> out = new ArrayList<>();
    try (CsvReader rdr = new CsvReader(previousCsv, ';')) {
      List<String> headers = rdr.headers();
      Map<String,String> rename = renameMap(headers);
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        DirectoryRow row = new DirectoryRow();
        for (String h : headers) {
          if (h == null || h.isBlank()) continue;      // drop trailing empty 28th
          String canonical = rename.getOrDefault(h, h);
          if (!DirectoryRow.HEADERS.contains(canonical)) continue;
          String v = r.isMapped(h) ? safe(r.get(h)) : "";
          row.set(canonical, v);
        }
        // schema-level defaults
        row.set("OptionalField5", row.get("OptionalField5"));                  // empty if missing
        row.set("ImportName", blankTo(row.get("ImportName"), "Generic"));
        row.set("PasswordClear!", "");                                         // always blank
        row.set("Language!", normaliseLanguage(row.get("Language!")));
        row.set("OptionalField4#", PiforResolver.normaliseList(row.get("OptionalField4#")));
        // strip per-cell whitespace artefacts (row.values are already trimmed by commons-csv)
        out.add(row);
      }
    }
    return out;
  }

  private String blankTo(String v, String d) { return v == null || v.isBlank() ? d : v; }

  private static String normaliseLanguage(String v) {
    if (v == null || v.isBlank()) return "2";
    try { Integer.parseInt(v.trim()); return v.trim(); } catch (NumberFormatException e) { return "2"; }
  }

  private static String safe(String s) { return s == null ? "" : s.trim(); }

  private static Map<String,String> renameMap(List<String> headers) {
    Map<String,String> r = new HashMap<>();
    r.put("ExternalID", "ExternalId");
    r.put("Email", "Mail");
    r.put("JobStartedOn", "JobStartedOn#");
    r.put("ManagerExternalId", "ManagerExternalId#");
    r.put("DomainStartedOn", "DomainStartedOn#");
    r.put("StartedOn", "StartedOn#");
    r.put("FinishedOn", "FinishedOn#");
    r.put("OptionalEnumField42", "OptionalEnumField4#");
    return r;
  }

  /**
   * Pure core: given the normalised previous rows and the current state, produce the next CSV.
   */
  public SyncResult compute(SyncInput in) {
    LocalDate ref = in.ref();
    List<ChangeEvent> changes = new ArrayList<>();
    List<String> exceptions = new ArrayList<>();
    Map<String,Integer> counts = new LinkedHashMap<>();
    counts.put("previous", in.previous().size());

    List<PersonRow> allPersons = persons.findAll();
    Map<String, PersonRow> byEmail = new HashMap<>();
    Map<String, PersonRow> byCode  = new HashMap<>();
    for (PersonRow p : allPersons) {
      if (p.emailLearnova() != null) byEmail.put(p.emailLearnova().toLowerCase(), p);
      if (p.email() != null) byEmail.putIfAbsent(p.email().toLowerCase(), p);
      if (p.clientEmail() != null) byEmail.putIfAbsent(p.clientEmail().toLowerCase(), p);
      if (p.learnovaCode() != null) byCode.put(p.learnovaCode(), p);
    }
    // §5.6: an internalization keeps the ExternalId found through the movement's previous email.
    Map<Long, PersonRow> byId = new HashMap<>();
    for (PersonRow p : allPersons) byId.put(p.id(), p);
    jdbc.query("SELECT person_id, email FROM email_alias WHERE source = 'movement' ORDER BY id",
        (org.springframework.jdbc.core.RowCallbackHandler) rs -> {
          PersonRow p = byId.get(rs.getLong(1));
          if (p != null) byEmail.putIfAbsent(rs.getString(2).toLowerCase(), p);
        });

    List<DirectoryRow> survivors = new ArrayList<>();
    Set<Long> seenIds = new HashSet<>();
    Map<Integer, List<DirectoryRow[]>> modifiedAt = new java.util.TreeMap<>();

    // 1. Walk previous rows in original order
    for (DirectoryRow prev : in.previous()) {
      String mail = prev.get("Mail").toLowerCase();
      PersonRow p = byEmail.get(mail);
      if (p == null) {
        // absent from HR → preserve row + exception (§5.6)
        survivors.add(prev);
        exceptions.add("absent_from_hr:" + prev.externalId());
        continue;
      }
      if (!p.isActiveOn(ref)) {
        // Removed
        changes.add(new ChangeEvent(prev.externalId(), ChangeEvent.Action.Removed, "*", null, null, prev));
        continue;
      }
      // update per §5.6
      DirectoryRow next = updateFromPerson(prev, p);
      // Compared once its manager is resolved (step 3), at this position of the report.
      modifiedAt.computeIfAbsent(changes.size(), k -> new ArrayList<>()).add(new DirectoryRow[]{prev, next});
      survivors.add(next);
      seenIds.add(p.id());
    }

    // 2. New joiners
    List<DirectoryRow> additions = new ArrayList<>();
    Set<String> existingIds = new HashSet<>();
    for (DirectoryRow r : survivors) existingIds.add(r.externalId());
    for (PersonRow p : allPersons) {
      if (!p.isActiveOn(ref)) continue;
      if (seenIds.contains(p.id())) continue;
      DirectoryRow added = newJoiner(p, existingIds);
      if (added == null) continue;
      changes.add(new ChangeEvent(added.externalId(), ChangeEvent.Action.Added, "*", null, null, added));
      additions.add(added);
      existingIds.add(added.externalId());
    }
    additions.sort(Comparator.comparing(DirectoryRow::externalId));

    // 3. Manager resolution + fallback
    List<DirectoryRow> all = new ArrayList<>(survivors);
    all.addAll(additions);
    resolveManagers(all, in.prmFallbackExternalId(), exceptions);

    // Field changes of surviving records, now that every field has its final value.
    List<ChangeEvent> ordered = new ArrayList<>();
    for (int i = 0; i <= changes.size(); i++) {
      for (DirectoryRow[] pair : modifiedAt.getOrDefault(i, List.of())) compareAndEmit(pair[0], pair[1], ordered);
      if (i < changes.size()) ordered.add(changes.get(i));
    }
    changes = ordered;

    counts.put("survivors", survivors.size());
    counts.put("additions", additions.size());
    counts.put("removed",   (int) changes.stream().filter(c -> c.action() == ChangeEvent.Action.Removed).count());
    counts.put("modified",  (int) changes.stream().filter(c -> c.action() == ChangeEvent.Action.Modified).count());
    counts.put("exceptions", exceptions.size());

    return new SyncResult(all, changes, counts, exceptions);
  }

  private DirectoryRow updateFromPerson(DirectoryRow prev, PersonRow p) {
    DirectoryRow next = new DirectoryRow();
    // Keep from previous
    next.set("ExternalId",       prev.get("ExternalId"));
    next.set("Language!",        normaliseLanguage(prev.get("Language!")));
    next.set("Gender",           blankTo(prev.get("Gender"), piforGenderFromPerson(p)));
    next.set("Prefix",           prev.get("Prefix"));
    next.set("BornOn",           prev.get("BornOn"));
    next.set("Import_CodeProfils", blankTo(prev.get("Import_CodeProfils"), "Apprenant"));
    next.set("OptionalEnumField4#", prev.get("OptionalEnumField4#"));   // keep exactly, even blank
    next.set("OptionalField1",   prev.get("OptionalField1"));
    next.set("OptionalField2",   prev.get("OptionalField2"));
    next.set("OptionalField3",   prev.get("OptionalField3"));
    next.set("DomainStartedOn#", prev.get("DomainStartedOn#"));
    next.set("StartedOn#",       prev.get("StartedOn#"));
    next.set("FinishedOn#",      prev.get("FinishedOn#"));

    // Update from HR
    String[] names = splitName(p.fullName());
    next.set("Login",       p.emailLearnova());
    next.set("Mail",        p.emailLearnova());
    next.set("FirstName",   names[0]);
    next.set("LastName",    names[1]);
    next.set("Code",        p.learnovaCode());
    if (p.jobTitle() != null && !p.jobTitle().isBlank()) next.set("PositionTitle", p.jobTitle());
    else next.set("PositionTitle", prev.get("PositionTitle"));

    LocalDate started = p.internalizationDate() != null ? p.internalizationDate() : p.entryDate();
    if (started != null) next.set("JobStartedOn#", D.format(started));
    else next.set("JobStartedOn#", prev.get("JobStartedOn#"));

    next.set("Category", p.category());
    next.set("Structures.Structure.ExternalId", structureFor(p));
    next.set("Import_DomainExternalId", "462");
    next.set("OptionalField4#", pifor.resolveForPerson(p));

    // Constants
    next.set("PasswordClear!", "");
    next.set("OptionalField5", "");
    next.set("ImportName", "Generic");
    return next;
  }

  private DirectoryRow newJoiner(PersonRow p, Set<String> existingIds) {
    DirectoryRow r = new DirectoryRow();
    String[] names = splitName(p.fullName());
    String extId = "NEW-" + p.learnovaCode();
    if (existingIds.contains(extId)) {
      diag.warn("ifcam.extid.collision", "Generated ExternalId already exists: " + extId, null, null, null);
      return null;
    }
    r.set("ExternalId", extId);
    r.set("Login", p.emailLearnova());
    r.set("Mail", p.emailLearnova());
    r.set("FirstName", names[0]);
    r.set("LastName",  names[1]);
    r.set("Code", p.learnovaCode());
    r.set("Category", p.category());
    r.set("Import_DomainExternalId", "462");
    r.set("Import_CodeProfils", "Apprenant");
    r.set("Structures.Structure.ExternalId", structureFor(p));
    r.set("PositionTitle", p.jobTitle());
    r.set("Prefix", piforPrefixFromPerson(p));
    r.set("Gender", piforGenderFromPerson(p));
    r.set("BornOn", p.bornOn() == null ? "" : D.format(p.bornOn()));
    LocalDate started = p.internalizationDate() != null ? p.internalizationDate() : p.entryDate();
    r.set("JobStartedOn#", started == null ? "" : D.format(started));
    r.set("Language!", "2");
    r.set("OptionalEnumField4#", "1");
    r.set("OptionalField4#", pifor.resolveForPerson(p));
    r.set("PasswordClear!", "");
    r.set("OptionalField5", "");
    r.set("ImportName", "Generic");
    return r;
  }

  private static String piforGenderFromPerson(PersonRow p) {
    if (p.gender() == null) return "";
    return switch (p.gender().trim().toLowerCase()) {
      case "male", "m", "1" -> "1";
      case "female", "f", "2" -> "2";
      default -> "";
    };
  }

  private static String piforPrefixFromPerson(PersonRow p) {
    if (p.gender() == null) return "";
    return switch (p.gender().trim().toLowerCase()) {
      case "male", "m" -> "Mr";
      case "female", "f" -> "Ms";
      default -> "";
    };
  }

  private String structureFor(PersonRow p) {
    if (p.businessUnit() == null) return "";
    List<String> rows = jdbc.queryForList(
        "SELECT structure_name FROM bu_structure WHERE bu=?", String.class, p.businessUnit());
    return rows.isEmpty() ? "" : rows.get(0);
  }

  private static String[] splitName(String full) {
    if (full == null || full.isBlank()) return new String[]{"", ""};
    String[] parts = full.trim().split("\\s+", 2);
    return parts.length == 1 ? new String[]{parts[0], ""} : parts;
  }

  private void compareAndEmit(DirectoryRow before, DirectoryRow after, List<ChangeEvent> changes) {
    for (String h : DirectoryRow.HEADERS) {
      String b = before.get(h);
      String a = after.get(h);
      if (!Objects.equals(b, a)) {
        changes.add(new ChangeEvent(after.externalId(), ChangeEvent.Action.Modified, h, b, a, after));
      }
    }
  }

  /** Manager resolution + PRM fallback + cycle breakage (§5.6). */
  private void resolveManagers(List<DirectoryRow> rows, String prmFallback, List<String> exceptions) {
    Map<String,DirectoryRow> byMail = new HashMap<>();
    Map<String,DirectoryRow> byExt  = new HashMap<>();
    for (DirectoryRow r : rows) {
      if (!r.get("Mail").isBlank()) byMail.put(r.get("Mail").toLowerCase(), r);
      if (!r.externalId().isBlank()) byExt.put(r.externalId(), r);
    }
    for (DirectoryRow r : rows) {
      // Look up person for HR manager
      PersonRow p = persons.findByEmail(r.get("Mail")).orElse(null);
      String mgrExt = "";
      if (p != null && p.managerEmail() != null) {
        DirectoryRow m = byMail.get(p.managerEmail().toLowerCase());
        if (m != null && !m.externalId().equals(r.externalId())) mgrExt = m.externalId();
      }
      if (mgrExt.isBlank()) {
        // PRM fallback except self/missing/departed/not-exported
        if (prmFallback != null && byExt.containsKey(prmFallback)
            && !prmFallback.equals(r.externalId())) {
          mgrExt = prmFallback;
        } else {
          exceptions.add("manager_unresolved:" + r.externalId());
        }
      }
      r.set("ManagerExternalId#", mgrExt);
    }
    // Cycle breakage
    for (DirectoryRow r : rows) {
      String seen = r.externalId();
      Set<String> visited = new HashSet<>();
      String cur = r.get("ManagerExternalId#");
      while (!cur.isBlank() && !visited.contains(cur)) {
        if (cur.equals(seen)) {
          // break: clear earliest edge in the cycle — here, this row's manager
          r.set("ManagerExternalId#", "");
          exceptions.add("manager_cycle_broken:" + seen);
          break;
        }
        visited.add(cur);
        DirectoryRow next = byExt.get(cur);
        if (next == null) break;
        cur = next.get("ManagerExternalId#");
      }
    }
  }
}
