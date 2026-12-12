package com.learnova.hub.ai;

import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@RequestMapping("/api/ai")
public class AiController {

  private final AiGateway gateway;

  public AiController(AiGateway gateway) { this.gateway = gateway; }

  /** The session token is forwarded, so the AI service reads only what this session may see. */
  @PostMapping("/chat")
  public AiGateway.Answer chat(@RequestBody AiGateway.ChatBody body,
                               @RequestHeader(value = "Authorization", required = false) String authorization) {
    return gateway.chat(body, authorization);
  }

  /**
   * Explains the dashboard the user is looking at, with its filters. The AI service reads the
   * same KPIs, for the same authorized population and reference date.
   */
  @PostMapping("/explain-kpis")
  public AiGateway.Answer explainKpis(@RequestBody(required = false) Map<String,Object> filter,
                                      @RequestHeader(value = "Authorization", required = false) String authorization) {
    StringBuilder q = new StringBuilder("Explain the training indicators and compliance");
    String bu = text(filter, "bu");
    if (bu != null) q.append(" for business unit ").append(bu);
    Object internal = filter == null ? null : filter.get("internal");
    if (Boolean.TRUE.equals(internal)) q.append(" for internal employees");
    if (Boolean.FALSE.equals(internal)) q.append(" for external employees");
    String from = date(filter, "from"), to = date(filter, "to");
    if (from != null && to != null) q.append(" between ").append(from).append(" and ").append(to);
    q.append(", identify the main risks and recommend corrective actions.");
    return gateway.chat(new AiGateway.ChatBody(q.toString()), authorization);
  }

  /** A filter value as plain text: letters, digits, spaces and a few separators only. */
  private static String text(Map<String,Object> filter, String key) {
    Object v = filter == null ? null : filter.get(key);
    if (v == null) return null;
    String s = v.toString().trim();
    return s.isEmpty() || s.length() > 60 || !s.matches("[\\p{L}\\p{N} &'./-]+") ? null : s;
  }

  private static String date(Map<String,Object> filter, String key) {
    String s = text(filter, key);
    return s != null && s.matches("\\d{4}-\\d{2}-\\d{2}") ? s : null;
  }
}
