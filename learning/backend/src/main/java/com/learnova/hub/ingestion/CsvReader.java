package com.learnova.hub.ingestion;

import org.apache.commons.csv.CSVFormat;
import org.apache.commons.csv.CSVParser;
import org.apache.commons.csv.CSVRecord;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.PushbackReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Iterator;
import java.util.List;

/** BOM-aware CSV reader. §4 — many inputs have UTF-8 BOM and `;` or `,` delimiter, CRLF. */
public final class CsvReader implements AutoCloseable {

  private final CSVParser parser;

  public CsvReader(Path file, char delimiter) throws IOException {
    InputStream in = Files.newInputStream(file);
    PushbackReader rdr = new PushbackReader(new InputStreamReader(in, StandardCharsets.UTF_8), 1);
    int first = rdr.read();
    if (first != -1 && first != 0xFEFF) rdr.unread(first); // BOM is ﻿ when read as UTF-8
    BufferedReader br = new BufferedReader(rdr);
    this.parser = CSVFormat.DEFAULT.builder()
        .setDelimiter(delimiter)
        .setHeader()
        .setSkipHeaderRecord(true)
        .setIgnoreEmptyLines(false)
        // The previous directory ends each line with a separator: an unnamed, empty last column.
        .setAllowMissingColumnNames(true)
        .build()
        .parse(br);
  }

  public List<String> headers() { return parser.getHeaderNames(); }

  public Iterator<CSVRecord> iterator() { return parser.iterator(); }

  @Override public void close() throws IOException { parser.close(); }
}
