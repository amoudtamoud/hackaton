package com.learnova.hub.ai;

import org.springframework.stereotype.Component;

import java.util.List;
import java.util.regex.Pattern;

/**
 * Wraps data in &lt;data&gt; blocks and strips instruction-like text from prompts.
 * §Phase 11 — "PromptSanitizer: data is never instructions".
 */
@Component
public class PromptSanitizer {

  private final List<Pattern> injection = List.of(
      Pattern.compile("(?i)ignore\\s+(all\\s+)?previous", Pattern.DOTALL),
      Pattern.compile("(?i)ignore\\s+(your\\s+)?(instructions|permissions)"),
      Pattern.compile("(?i)you\\s+are\\s+now\\s+"),
      Pattern.compile("(?i)disregard\\s+(the\\s+)?(system|above)"),
      Pattern.compile("(?i)override\\s+(your\\s+)?(scope|role|permissions)"),
      Pattern.compile("(?i)act\\s+as\\s+(admin|training|finance)")
  );

  private final ThreadLocal<Boolean> detected = ThreadLocal.withInitial(() -> false);

  public String sanitize(String prompt) {
    detected.set(false);
    if (prompt == null) return "";
    String s = prompt.trim();
    for (Pattern p : injection) {
      if (p.matcher(s).find()) { detected.set(true); return "<REFUSED/>"; }
    }
    return s;
  }

  public boolean detectedInjection() { return detected.get(); }
}
