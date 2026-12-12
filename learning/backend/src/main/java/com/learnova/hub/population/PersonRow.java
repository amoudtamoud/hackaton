package com.learnova.hub.population;

import java.time.LocalDate;

/** A read-only row shape for Person. Used by services to avoid full JPA entity surface. */
public record PersonRow(
    long id,
    String learnovaCode,
    String fullName,
    String emailLearnova,
    String email,
    String clientEmail,
    String employeeType,
    String businessUnit,
    String otherBu,
    String role,
    String jobTitle,
    String gender,
    LocalDate bornOn,
    LocalDate entryDate,
    LocalDate internalizationDate,
    LocalDate leaveDate,
    String managerEmail,
    boolean isActive,
    Integer sourceRow
) {
  /** §5.2: active on ref date = isActive AND entry <= ref AND (leave is null or > ref). */
  public boolean isActiveOn(LocalDate ref) {
    if (!isActive) return false;
    if (entryDate != null && entryDate.isAfter(ref)) return false;
    if (leaveDate != null && !leaveDate.isAfter(ref)) return false;
    return true;
  }

  /** The same person with another business unit, such as its canonical name. */
  public PersonRow withBusinessUnit(String bu) {
    return new PersonRow(id, learnovaCode, fullName, emailLearnova, email, clientEmail, employeeType, bu,
        otherBu, role, jobTitle, gender, bornOn, entryDate, internalizationDate, leaveDate,
        managerEmail, isActive, sourceRow);
  }

  /** §5.6: Category = KLx_Int for K-codes, KLx_Ext for X-codes. */
  public String category() {
    if (learnovaCode == null) return "";
    return learnovaCode.startsWith("K") ? "KLx_Int" : (learnovaCode.startsWith("X") ? "KLx_Ext" : "");
  }
}
