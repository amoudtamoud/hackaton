package com.learnova.hub.parameter;

import com.learnova.hub.event.DomainEventPublisher;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Supplier;

/**
 * Persistent, editable, audited parameters (§5.1).
 * Reads flow through here; every write emits a {@code parameter.changed} audit event.
 */
@Service
public class ParameterService {

  private final JdbcTemplate jdbc;
  private final DomainEventPublisher events;

  public ParameterService(JdbcTemplate jdbc, DomainEventPublisher events) {
    this.jdbc = jdbc;
    this.events = events;
  }

  /** Parameter values read during {@link #pinned}, per thread: one read per key and call. */
  private final ThreadLocal<Map<String, Optional<String>>> pinned = new ThreadLocal<>();

  /**
   * Run work that reads parameters many times (a compliance evaluation reads several for each
   * obligation) with each value read once, so that the whole calculation also uses one consistent
   * set of values. Nothing is kept after the call.
   */
  public <T> T pinned(Supplier<T> work) {
    if (pinned.get() != null) return work.get();
    pinned.set(new java.util.HashMap<>());
    try {
      return work.get();
    } finally {
      pinned.remove();
    }
  }

  public Optional<String> get(String key) {
    Map<String, Optional<String>> values = pinned.get();
    return values == null ? load(key) : values.computeIfAbsent(key, this::load);
  }

  private Optional<String> load(String key) {
    List<String> rows = jdbc.queryForList(
        "SELECT value_ FROM parameter WHERE key_ = ?", String.class, key);
    return rows.isEmpty() ? Optional.empty() : Optional.of(rows.get(0));
  }

  public int getInt(String key, int def) {
    return get(key).map(Integer::parseInt).orElse(def);
  }

  public void set(String key, String value, String actor) {
    set(key, value, actor, "Training");
  }

  /** As {@link #set(String, String, String)}, recording the role that made the change. */
  public void set(String key, String value, String actor, String role) {
    if (pinned.get() != null) pinned.get().remove(key);
    String before = get(key).orElse(null);
    if (before == null) {
      jdbc.update("INSERT INTO parameter(key_, value_, updated_by) VALUES (?,?,?)",
          key, value, actor);
    } else {
      jdbc.update("UPDATE parameter SET value_=?, updated_at=CURRENT_TIMESTAMP, updated_by=? WHERE key_=?",
          value, actor, key);
    }
    events.publish("parameter.changed", "parameter", key,
        before == null ? null : Map.of("value", before), Map.of("value", value), actor, role);
  }

  public Map<String,String> all() {
    return jdbc.query("SELECT key_, value_ FROM parameter", rs -> {
      var m = new java.util.LinkedHashMap<String,String>();
      while (rs.next()) m.put(rs.getString(1), rs.getString(2));
      return m;
    });
  }
}
