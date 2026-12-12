package com.learnova.hub.ai;

import com.learnova.hub.security.Session;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * §Phase 11. Template answers that quote the deterministic tool outputs verbatim.
 * Works without any LLM key — AT12 requires the app to function end-to-end in this mode.
 */
@Component
public class FallbackIntentEngine {

  public AiGateway.Answer answer(Session s, String prompt, Map<String,String> tools) {
    String name = s.email().split("@")[0];
    if (tools.isEmpty() || (tools.size() == 1 && tools.values().iterator().next().equals("unavailable"))) {
      return new AiGateway.Answer(
          "I don't have data to answer that for your scope. (unavailable)", java.util.List.copyOf(tools.keySet()), false);
    }
    StringBuilder sb = new StringBuilder();
    sb.append("Hi ").append(name).append(",\n");
    for (var entry : tools.entrySet()) {
      sb.append("- ").append(entry.getKey()).append(": ").append(entry.getValue()).append("\n");
    }
    sb.append("These numbers come from the dashboards; they refresh with every import.");
    return new AiGateway.Answer(sb.toString(), java.util.List.copyOf(tools.keySet()), false);
  }

  /** Called when AnswerVerifier rejects the chat answer. Return only numbers that are in tool outputs. */
  public String safeTemplate(Session s, String prompt, Map<String,String> tools) {
    return "Deterministic numbers for your scope:\n" + String.join("\n",
        tools.entrySet().stream().map(e -> "- " + e.getKey() + ": " + e.getValue()).toList());
  }
}
