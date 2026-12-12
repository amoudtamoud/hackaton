package com.learnova.hub.ingestion;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.util.Map;

@Component
public class Diagnostics {

  private final JdbcTemplate jdbc;
  private final ObjectMapper json = new ObjectMapper();

  public Diagnostics(JdbcTemplate jdbc) { this.jdbc = jdbc; }

  public void info(String code, String msg, String file, Integer row, Map<String,?> details) {
    emit("info", code, msg, file, row, details);
  }

  public void warn(String code, String msg, String file, Integer row, Map<String,?> details) {
    emit("warn", code, msg, file, row, details);
  }

  public void error(String code, String msg, String file, Integer row, Map<String,?> details) {
    emit("error", code, msg, file, row, details);
  }

  private void emit(String sev, String code, String msg, String file, Integer row, Map<String,?> details) {
    String detailsJson = details == null ? null : write(details);
    jdbc.update(
        "INSERT INTO diagnostic(file_name,row_number,severity,code,message,details) VALUES(?,?,?,?,?,?)",
        file, row, sev, code, msg, detailsJson);
  }

  private String write(Map<String,?> m) {
    try { return json.writeValueAsString(m); }
    catch (JsonProcessingException e) { return "{}"; }
  }
}
