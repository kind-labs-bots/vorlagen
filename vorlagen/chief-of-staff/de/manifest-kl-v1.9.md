KIND-LABS-UPDATE-MANIFEST/1
vorlage: chief-of-staff
sprache: de
version: 1.9.0
folgt_auf: 1.8.1, 1.8.2, 1.8.3, 1.8.4, 1.8.5
datum: 2026-12-21
payload_url: https://raw.githubusercontent.com/kind-labs-bots/vorlagen/release/vorlagen/chief-of-staff/de/payload-v1.9.0.md
payload_sha256: 9146dd8ef54b4fcf5c31eacc0cc332fd2869111d42e85cb4ecf05f9ea913d903
---
changelog:
- Multi-Bot-Update-Orchestrierung (B-02, Option 1 Lean-Pull, Entscheidung J2 + Option A): Chief of Staff koordiniert den zentralen Wochen-Takt per schreibgeschütztem Weckruf an Sub-Bots im Organigramm und ermöglicht ein gebundenes Sammel-Ja direkt im CoS-Chat (mit Plattform-Metadaten-Absenderprüfung, Einmal-correlation_id, 24h-TTL und strikter Inhaltsfreiheit für Schutzklasse A).
- Praxisgerechte Update-UX (B-04): aktiver Bestätigungshinweis und eindeutiges sinngemäßes Nutzer-Ja bei unverändert strenger Fail-Closed-Negativliste.
- Organigramm und Kommunikationswege (Schutzklassen A/B, additiver Nachtrag) als dritter Sperrblock neben Grenzen und Updates von Kind Labs im Grundprompt 1.9.0 verankert.
- Prompt-Injection-Schutz (P1) in Arbeitsweise 1:1 aus 1.8.5 unverändert; Prüfskript-Anker 82cdccfd090a unverändert; 0 SKILL-Blöcke im Payload (0 Duplikat-Skills für alle Stände ab 1.8.1).
Blöcke: Arbeitsweise
