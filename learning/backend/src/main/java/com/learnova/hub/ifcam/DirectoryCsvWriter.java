package com.learnova.hub.ifcam;

import org.apache.commons.csv.CSVFormat;
import org.apache.commons.csv.CSVPrinter;

import java.io.BufferedWriter;
import java.io.IOException;
import java.io.OutputStreamWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

/**
 * Writer for the IFCAM directory CSV and the Change Report CSV (§5.6).
 * UTF-8 BOM, `;` for directory / `,` for change report, CRLF, standard double-quote escaping.
 */
public final class DirectoryCsvWriter {

  private DirectoryCsvWriter() {}

  public static void writeDirectory(Path outFile, List<DirectoryRow> rows) throws IOException {
    Files.createDirectories(outFile.getParent());
    try (var out = Files.newOutputStream(outFile);
         var bw  = new BufferedWriter(new OutputStreamWriter(out, StandardCharsets.UTF_8))) {
      out.write(new byte[]{(byte)0xEF, (byte)0xBB, (byte)0xBF});
      CSVFormat fmt = CSVFormat.DEFAULT.builder()
          .setDelimiter(';')
          .setRecordSeparator("\r\n")
          .setHeader(DirectoryRow.HEADERS.toArray(new String[0]))
          .build();
      try (CSVPrinter p = new CSVPrinter(bw, fmt)) {
        for (DirectoryRow r : rows) {
          Object[] vals = new Object[DirectoryRow.HEADERS.size()];
          for (int i = 0; i < vals.length; i++) vals[i] = r.get(DirectoryRow.HEADERS.get(i));
          p.printRecord(vals);
        }
      }
    }
  }

  public static void writeChangeReport(Path outFile, List<DirectorySyncService.ChangeEvent> events) throws IOException {
    Files.createDirectories(outFile.getParent());
    try (var out = Files.newOutputStream(outFile);
         var bw  = new BufferedWriter(new OutputStreamWriter(out, StandardCharsets.UTF_8))) {
      out.write(new byte[]{(byte)0xEF, (byte)0xBB, (byte)0xBF});
      CSVFormat fmt = CSVFormat.DEFAULT.builder()
          .setDelimiter(',')
          .setRecordSeparator("\r\n")
          .setHeader("ExternalId","Action","Field","Before","After")
          .build();
      try (CSVPrinter p = new CSVPrinter(bw, fmt)) {
        for (DirectorySyncService.ChangeEvent e : events) {
          String before, after;
          if (e.action() == DirectorySyncService.ChangeEvent.Action.Added) {
            before = ""; after = canonicalJson(e.fullRow());
          } else if (e.action() == DirectorySyncService.ChangeEvent.Action.Removed) {
            before = canonicalJson(e.fullRow()); after = "";
          } else {
            before = e.before() == null ? "" : e.before();
            after  = e.after()  == null ? "" : e.after();
          }
          p.printRecord(e.externalId(), e.action().name(), e.field(), before, after);
        }
      }
    }
  }

  private static String canonicalJson(DirectoryRow row) {
    StringBuilder sb = new StringBuilder("{");
    boolean first = true;
    for (String h : DirectoryRow.HEADERS) {
      if (!first) sb.append(',');
      sb.append('"').append(h).append("\":\"")
          .append(row.get(h).replace("\\", "\\\\").replace("\"", "\\\""))
          .append('"');
      first = false;
    }
    sb.append('}');
    return sb.toString();
  }
}
