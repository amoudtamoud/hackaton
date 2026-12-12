package com.learnova.hub.ingestion;

import org.apache.poi.ss.usermodel.*;
import org.apache.poi.xssf.usermodel.XSSFWorkbook;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.List;

/** XLSX reader using POI native types (§Phase 3 note). */
public final class XlsxReader implements AutoCloseable {

  private final Workbook wb;

  public XlsxReader(Path file) throws IOException {
    try (InputStream in = Files.newInputStream(file)) {
      this.wb = new XSSFWorkbook(in);
    }
  }

  public Sheet sheet(int i) { return wb.getSheetAt(i); }
  public Sheet sheet(String name) { return wb.getSheet(name); }

  public List<String> headerRow(Sheet s, int row) {
    Row r = s.getRow(row);
    List<String> out = new ArrayList<>();
    if (r == null) return out;
    for (int c = 0; c < r.getLastCellNum(); c++) {
      Cell cell = r.getCell(c);
      out.add(cell == null ? "" : cell.getStringCellValue());
    }
    return out;
  }

  public String str(Cell c) {
    if (c == null) return "";
    LocalDate iso = isoDateCell(c);
    if (iso != null) return iso.toString();
    return switch (c.getCellType()) {
      case STRING -> c.getStringCellValue();
      case NUMERIC -> DateUtil.isCellDateFormatted(c)
          ? LocalDate.ofInstant(c.getDateCellValue().toInstant(), ZoneId.systemDefault()).toString()
          : stripTrailingZero(c.getNumericCellValue());
      case BOOLEAN -> Boolean.toString(c.getBooleanCellValue());
      case FORMULA -> {
        try { yield c.getStringCellValue(); }
        catch (Exception ex) { yield stripTrailingZero(c.getNumericCellValue()); }
      }
      default -> "";
    };
  }

  /** A row without any value, such as a formatted but empty row after the data. */
  public boolean isBlank(Row r) {
    if (r == null) return true;
    for (Cell c : r) if (!str(c).isBlank()) return false;
    return true;
  }

  public LocalDate date(Cell c) {
    if (c == null) return null;
    LocalDate iso = isoDateCell(c);
    if (iso != null) return iso;
    if (c.getCellType() == CellType.NUMERIC && DateUtil.isCellDateFormatted(c)) {
      return LocalDate.ofInstant(c.getDateCellValue().toInstant(), ZoneId.systemDefault());
    }
    String s = str(c).trim();
    if (s.isEmpty()) return null;
    try { return LocalDate.parse(s); } catch (Exception ignored) {}
    for (String fmt : new String[]{"dd/MM/yyyy", "d/M/yyyy", "yyyy-MM-dd"}) {
      try { return LocalDate.parse(s, java.time.format.DateTimeFormatter.ofPattern(fmt)); }
      catch (Exception ignored) {}
    }
    return null;
  }

  /**
   * A cell of type "d" holds an ISO 8601 date, such as 2020-01-01T12:00:00.000Z. POI cannot read
   * that type, so its raw XML is read instead. Null for any other cell.
   */
  private static LocalDate isoDateCell(Cell c) {
    if (!(c instanceof org.apache.poi.xssf.usermodel.XSSFCell x)) return null;
    org.apache.xmlbeans.XmlCursor cursor = x.getCTCell().newCursor();
    try {
      if (!"d".equals(cursor.getAttributeText(new javax.xml.namespace.QName("t")))) return null;
    } finally {
      cursor.dispose();
    }
    String v = x.getCTCell().getV();
    if (v == null || v.length() < 10) return null;
    try {
      return LocalDate.parse(v.substring(0, 10));
    } catch (java.time.format.DateTimeParseException e) {
      return null;
    }
  }

  private static String stripTrailingZero(double d) {
    if (d == Math.floor(d) && !Double.isInfinite(d)) return Long.toString((long) d);
    return Double.toString(d);
  }

  @Override public void close() throws IOException { wb.close(); }
}
