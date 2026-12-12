package com.learnova.hub.ai;

import org.springframework.stereotype.Component;

import java.util.Collection;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * §Phase 11. Every number in the answer must also appear in one of the tool outputs.
 * Else the gateway falls back to a safe template.
 */
@Component
public class AnswerVerifier {

  private static final Pattern NUM = Pattern.compile("-?\\d+(?:[.,]\\d+)?");

  public boolean verify(String answerText, Collection<String> toolOutputs) {
    if (answerText == null) return true;
    List<String> numbers = extractNumbers(answerText);
    if (numbers.isEmpty()) return true;
    for (String n : numbers) {
      boolean seen = false;
      for (String o : toolOutputs) if (o != null && o.contains(n)) { seen = true; break; }
      if (!seen) return false;
    }
    return true;
  }

  private List<String> extractNumbers(String s) {
    Matcher m = NUM.matcher(s);
    List<String> out = new java.util.ArrayList<>();
    while (m.find()) out.add(m.group());
    return out;
  }
}
