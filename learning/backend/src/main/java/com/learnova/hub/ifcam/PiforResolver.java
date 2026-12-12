package com.learnova.hub.ifcam;

import com.learnova.hub.population.PersonRow;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.*;
import java.util.regex.Pattern;

/**
 * §5.5 PIFOR rules. Ascending priority, first match wins; Category &amp; BU exact (`*` = any);
 * RoleRegex case-insensitive on HR Role (null → ""). Codes come from <code>pifor_group_code</code>.
 * Returns a normalised (trim, dedupe, sort, pipe-joined) PIFOR list.
 */
@Service
public class PiforResolver {

  private final JdbcTemplate jdbc;

  public PiforResolver(JdbcTemplate jdbc) { this.jdbc = jdbc; }

  public record Rule(int priority, String category, String bu, String roleRegex, String targetGroup) {}

  public List<Rule> rules() {
    return jdbc.query("SELECT priority,category,bu,role_regex,target_group FROM pifor_rule ORDER BY priority ASC",
        (rs, i) -> new Rule(rs.getInt(1), rs.getString(2), rs.getString(3), rs.getString(4), rs.getString(5)));
  }

  public Optional<Rule> match(PersonRow p) {
    if (p == null) return Optional.empty();
    String category = p.category();
    String bu = p.businessUnit() == null ? "" : p.businessUnit();
    String role = p.role() == null ? "" : p.role();
    for (Rule r : rules()) {
      if (!r.category().equals(category)) continue;
      if (!r.bu().equals("*") && !r.bu().equals(bu)) continue;
      Pattern re = Pattern.compile(r.roleRegex(), Pattern.CASE_INSENSITIVE);
      if (re.matcher(role).find()) return Optional.of(r);
    }
    return Optional.empty();
  }

  public List<String> codesForGroup(String group) {
    return jdbc.queryForList(
        "SELECT code FROM pifor_group_code WHERE target_group=? ORDER BY code ASC",
        String.class, group);
  }

  /** Normalise a raw PIFOR list from the old directory: trim tokens, dedupe, sort, pipe-joined. */
  public static String normaliseList(String raw) {
    if (raw == null || raw.isBlank()) return "";
    Set<String> set = new TreeSet<>();
    for (String t : raw.split("\\|")) {
      String x = t.trim();
      if (!x.isEmpty()) set.add(x);
    }
    return String.join("|", set);
  }

  public String resolveForPerson(PersonRow p) {
    return match(p).map(r -> {
      List<String> codes = codesForGroup(r.targetGroup());
      return String.join("|", new TreeSet<>(codes));
    }).orElse("");
  }
}
