package com.learnova.hub.ifcam;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** One 28-column row of the IFCAM directory (§5.6). Values are STRINGS as they go to the CSV. */
public class DirectoryRow {

  /** The 28 header names in the required output order (§5.6). */
  public static final List<String> HEADERS = List.of(
      "ExternalId", "Login", "LastName", "FirstName", "Mail",
      "Import_DomainExternalId", "Structures.Structure.ExternalId", "Import_CodeProfils",
      "Prefix", "PositionTitle", "JobStartedOn#", "Category", "ManagerExternalId#",
      "Code", "PasswordClear!", "Gender", "BornOn",
      "DomainStartedOn#", "StartedOn#", "FinishedOn#", "Language!",
      "OptionalField1", "OptionalField2", "OptionalField3",
      "OptionalField4#", "OptionalEnumField4#", "OptionalField5", "ImportName"
  );

  private final Map<String,String> values = new LinkedHashMap<>();

  public DirectoryRow() {
    for (String h : HEADERS) values.put(h, "");
  }

  public static DirectoryRow blank() { return new DirectoryRow(); }

  public String get(String header) { return values.getOrDefault(header, ""); }

  public DirectoryRow set(String header, String v) {
    if (!values.containsKey(header))
      throw new IllegalArgumentException("Unknown IFCAM header: " + header);
    values.put(header, v == null ? "" : v);
    return this;
  }

  /** The externalId identifies the row — used as diff key. */
  public String externalId() { return get("ExternalId"); }

  public Map<String,String> asMap() { return Map.copyOf(values); }
}
