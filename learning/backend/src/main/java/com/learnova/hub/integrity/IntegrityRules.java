package com.learnova.hub.integrity;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * Deterministic detection of suspicious learning activity. A pure function: the same activities
 * and thresholds always give the same signals. The AI never decides what is flagged; it only
 * triages these signals for a human reviewer.
 *
 * <p>The sources only carry dates, not times, so every rule works on calendar days. Only sources
 * that report hours viewed are checked against hours: LinkedIn reports none.
 */
public final class IntegrityRules {
  private IntegrityRules() {}

  public static final String BURST = "BURST";
  public static final String TOO_FAST = "TOO_FAST";
  public static final String NO_ACTIVITY = "NO_ACTIVITY";
  public static final String DAY_OVERLOAD = "DAY_OVERLOAD";
  public static final List<String> ALL = List.of(BURST, TOO_FAST, NO_ACTIVITY, DAY_OVERLOAD);

  /** Sources whose rows report the hours a person actually spent. */
  public static final Set<String> HOURS_SOURCES = Set.of("IFCAM", "Pluralsight", "Supplementary");

  /** One completed learning activity. Hours are null when the source does not report them. */
  public record Activity(String key, String source, long personId, String courseId, String title,
                         LocalDate started, LocalDate completed, Double observedHours,
                         Double durationHours) {}

  public record Thresholds(int burstMinCompletions, double tooFastRatio, double dayOverloadHours) {
    public static final Thresholds DEFAULTS = new Thresholds(5, 0.25, 8.0);
  }

  /** A detected anomaly, with the evidence a reviewer needs and a plain sentence. */
  public record Signal(String rule, long personId, String flagKey, LocalDate date, String summary,
                       Map<String, Object> evidence) {}

  /** How many completions each rule could examine: the rest lack the data the rule needs. */
  public record Coverage(int completions, int checkedForHours, int missingHours,
                         int checkedForDuration, int missingDuration) {}

  public static List<Signal> detect(List<Activity> activities, Thresholds t) {
    List<Activity> done = activities.stream().filter(a -> a.completed() != null)
        .sorted(Comparator.comparing(Activity::key)).toList();
    List<Signal> out = new ArrayList<>();
    Map<Long, Map<LocalDate, List<Activity>>> byDay = new TreeMap<>();
    for (Activity a : done) {
      byDay.computeIfAbsent(a.personId(), k -> new TreeMap<>())
          .computeIfAbsent(a.completed(), k -> new ArrayList<>()).add(a);
    }

    byDay.forEach((person, days) -> days.forEach((day, list) -> {
      // R1: many completions by one person on one day.
      if (list.size() >= t.burstMinCompletions()) {
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("date", day.toString());
        ev.put("completions", list.size());
        ev.put("threshold", t.burstMinCompletions());
        ev.put("activities", list.stream().map(IntegrityRules::brief).toList());
        out.add(new Signal(BURST, person, BURST + ":" + person + ":" + day, day,
            list.size() + " completions on " + day + " (review threshold: "
                + t.burstMinCompletions() + " per day).", ev));
      }
      // R4: the catalogue time of the courses completed that day does not fit in a working day.
      List<Activity> timed = list.stream()
          .filter(a -> a.durationHours() != null && a.durationHours() > 0).toList();
      double total = timed.stream().mapToDouble(Activity::durationHours).sum();
      if (total > t.dayOverloadHours()) {
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("date", day.toString());
        ev.put("totalDurationHours", round(total));
        ev.put("threshold", t.dayOverloadHours());
        ev.put("activities", timed.stream().map(IntegrityRules::brief).toList());
        out.add(new Signal(DAY_OVERLOAD, person, DAY_OVERLOAD + ":" + person + ":" + day, day,
            "Courses completed on " + day + " total " + round(total)
                + " h of catalogue time (review threshold: " + round(t.dayOverloadHours()) + " h).", ev));
      }
    }));

    for (Activity a : done) {
      if (!HOURS_SOURCES.contains(a.source()) || a.observedHours() == null) continue;
      // R3: completed with zero hours recorded. Missing hours are a data gap, not a signal.
      if (a.observedHours() == 0) {
        Map<String, Object> ev = brief(a);
        out.add(new Signal(NO_ACTIVITY, a.personId(), NO_ACTIVITY + ":" + a.key(), a.completed(),
            "\"" + a.title() + "\" completed on " + a.completed() + " with 0 h of activity recorded by "
                + a.source() + ".", ev));
        continue;
      }
      // R2: completed in far less time than the course normally takes.
      if (a.durationHours() != null && a.durationHours() > 0) {
        double ratio = a.observedHours() / a.durationHours();
        if (ratio < t.tooFastRatio()) {
          Map<String, Object> ev = brief(a);
          ev.put("ratio", round(ratio));
          ev.put("threshold", t.tooFastRatio());
          out.add(new Signal(TOO_FAST, a.personId(), TOO_FAST + ":" + a.key(), a.completed(),
              "\"" + a.title() + "\" completed with " + round(a.observedHours()) + " h of "
                  + round(a.durationHours()) + " h expected (" + percent(ratio)
                  + "; review threshold: " + percent(t.tooFastRatio()) + ").", ev));
        }
      }
    }
    out.sort(Comparator.comparing(Signal::flagKey));
    return out;
  }

  public static Coverage coverage(List<Activity> activities) {
    int completions = 0, hours = 0, missingHours = 0, duration = 0, missingDuration = 0;
    for (Activity a : activities) {
      if (a.completed() == null) continue;
      completions++;
      if (HOURS_SOURCES.contains(a.source()) && a.observedHours() != null) hours++;
      else missingHours++;
      if (a.durationHours() != null && a.durationHours() > 0) duration++;
      else missingDuration++;
    }
    return new Coverage(completions, hours, missingHours, duration, missingDuration);
  }

  private static Map<String, Object> brief(Activity a) {
    Map<String, Object> m = new LinkedHashMap<>();
    m.put("activityKey", a.key());
    m.put("source", a.source());
    m.put("courseId", a.courseId());
    m.put("title", a.title());
    m.put("startedOn", a.started() == null ? null : a.started().toString());
    m.put("completedOn", a.completed().toString());
    m.put("observedHours", a.observedHours() == null ? null : round(a.observedHours()));
    m.put("durationHours", a.durationHours() == null ? null : round(a.durationHours()));
    return m;
  }

  /** Two decimals, so the same value is written the same way in every summary and evidence. */
  static double round(double v) {
    return BigDecimal.valueOf(v).setScale(2, RoundingMode.HALF_UP).doubleValue();
  }

  private static String percent(double ratio) {
    return BigDecimal.valueOf(ratio * 100).setScale(0, RoundingMode.HALF_UP).toPlainString() + "%";
  }
}
