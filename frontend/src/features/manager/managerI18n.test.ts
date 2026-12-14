/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { describe, expect, it } from "vitest";
import { managerText } from "./managerI18n";

describe("Manager i18n", () => {
  it("uses French translations and interpolates values", () => {
    expect(managerText("Manager", "fr")).toBe("Manager");
    expect(managerText("Bucket {name}", "fr", { name: "research" })).toBe("Bucket research");
    expect(managerText("Buckets", "fr")).toBe("Buckets");
    expect(managerText("Versioning", "fr")).toBe("Gestion des versions");
    expect(managerText("Lifecycle", "fr")).toBe("Cycle de vie");
    expect(managerText("Destination bucket ARN", "fr")).toBe("ARN du bucket de destination");
    expect(managerText("Add tag", "fr")).toBe("Ajouter un tag");
    expect(managerText("Bucket {name}", "fr", { name: "research" })).toBe("Bucket research");
    expect(managerText("Logical bytes", "fr")).toBe("Octets logiques");
    expect(managerText("Object versions are retained.", "fr")).toBe("Les versions des objets sont conservées.");
    expect(managerText("Static website hosting is not configured.", "fr")).toBe("L’hébergement de site Web statique n’est pas configuré.");
    expect(managerText("Server access logging is disabled.", "fr")).toBe("La journalisation des accès au serveur est désactivée.");
    expect(managerText("Recalculate", "fr")).toBe("Recalculer");
    expect(managerText("Ingress", "fr")).toBe("Trafic entrant");
    expect(managerText("Egress", "fr")).toBe("Trafic de sortie");
    expect(managerText("{count} op", "fr", { count: 1 })).toBe("1 opération");
    expect(managerText("{count} ops", "fr", { count: 33 })).toBe("33 opérations");
    expect(managerText("{count} subject", "fr", { count: 1 })).toBe("1 sujet");
    expect(managerText("{count} bucket", "fr", { count: 1 })).toBe("1 bucket");
    expect(managerText("{count} period", "fr", { count: 1 })).toBe("1 période");
    expect(managerText("{title} window", "fr", { title: "Historique d'utilisation" })).toBe("Période — Historique d'utilisation");
    expect(managerText("{count} topic notifications", "fr", { count: 2 })).toBe("2 notifications de topic");
    expect(managerText("{count} keys", "fr", { count: 2 })).toBe("2 clés");
    expect(managerText("Topic '{name}' created.", "fr", { name: "events" })).toBe("Topic « events » créé.");
    expect(managerText("IAM user details", "fr")).toBe("Détails de l’utilisateur IAM");
    expect(managerText("Role tags", "fr")).toBe("Tags du rôle");
    expect(managerText("Search destination contexts", "fr")).toBe("Rechercher des contextes de destination");
    expect(managerText("Select page", "fr")).toBe("Sélectionner la page");
    expect(managerText("Sort by", "fr")).toBe("Trier par");
    expect(managerText("Direction", "fr")).toBe("Direction");
    expect(managerText("Ascending", "fr")).toBe("Croissant");
    expect(managerText("Descending", "fr")).toBe("Décroissant");
    expect(managerText(
      "Read-only checks run first. Tests that temporarily change source\n            protections require a separate confirmation. No copy starts from\n            this screen.",
      "fr",
    )).toContain("protections de la source");
  });

  it("preserves S3 and IAM technical literals", () => {
    expect(managerText("s3:GetObject", "fr")).toBe("s3:GetObject");
    expect(managerText("logs-bucket", "fr")).toBe("logs-bucket");
    expect(managerText("inline-policy", "fr")).toBe("inline-policy");
    expect(managerText("s3:GetObject", "de")).toBe("s3:GetObject");
    expect(managerText("s3:GetObject", "zh")).toBe("s3:GetObject");
  });

  it("uses German and Simplified Chinese Manager translations", () => {
    expect(managerText("Actions", "de")).toBe("Aktionen");
    expect(managerText("Actions", "zh")).toBe("操作");
    expect(managerText("Bucket", "de")).toBe("Bucket");
    expect(managerText("Bucket", "zh")).toBe("存储桶");
    expect(managerText("Versioning", "de")).toBe("Versionierung");
    expect(managerText("Versioning", "zh")).toBe("版本控制");
    expect(managerText("Lifecycle", "de")).toBe("Lebenszyklus");
    expect(managerText("Lifecycle", "zh")).toBe("生命周期");
    expect(managerText("View all {label}", "de", { label: "Benutzer" })).toBe("Alle Benutzer anzeigen");
    expect(managerText("View all {label}", "zh", { label: "用户" })).toBe("查看所有用户");
    expect(managerText("Quota status for {label}", "zh", { label: "存储" })).toBe("存储的配额状态");
    expect(managerText("Migration actions", "de")).toBe("Migrationsaktionen");
    expect(managerText("Migration actions", "zh")).toBe("迁移操作");
    expect(managerText("Select page", "de")).toBe("Seite auswählen");
    expect(managerText("Select page", "zh")).toBe("选择本页");
    expect(managerText("Sort by", "de")).toBe("Sortieren nach");
    expect(managerText("Sort by", "zh")).toBe("排序依据");
    expect(managerText("Ascending", "de")).toBe("Aufsteigend");
    expect(managerText("Ascending", "zh")).toBe("升序");
    expect(managerText("Source only ({count})", "de", { count: 3 })).toBe("Nur Quelle (3)");
    expect(managerText("Source only ({count})", "zh", { count: 3 })).toBe("仅源端 (3)");
    expect(managerText("Bucket name is required.", "de")).toBe("Bucket-Name ist erforderlich.");
    expect(managerText("Bucket name is required.", "zh")).toBe("必须填写存储桶名称。");
    expect(managerText("Logical bytes", "de")).toBe("Logische Bytes");
    expect(managerText("Logical bytes", "zh")).toBe("逻辑字节数");
    expect(managerText("Static website hosting is not configured.", "de")).toBe("Das Hosting der statischen Website ist nicht konfiguriert.");
    expect(managerText("Static website hosting is not configured.", "zh")).toBe("未配置静态网站托管。");
    expect(managerText("Server access logging is disabled.", "de")).toBe("Die Server-Zugriffsprotokollierung ist deaktiviert.");
    expect(managerText("Server access logging is disabled.", "zh")).toBe("服务器访问日志已禁用。");
    expect(managerText("Recalculate", "de")).toBe("Neu berechnen");
    expect(managerText("Recalculate", "zh")).toBe("重新计算");
    expect(managerText("{count} topic notification", "de", { count: 1 })).toBe("1 Topic-Benachrichtigung");
    expect(managerText("{count} topic notification", "zh", { count: 1 })).toBe("1 个主题通知");
    expect(managerText("Maximum session duration (seconds)", "de")).toBe("Maximale Sitzungsdauer (Sekunden)");
    expect(managerText("IAM group details", "zh")).toBe("IAM 组详情");
    expect(managerText("S3 rejects new PUT ACLs that grant public access to buckets or objects.", "de"))
      .toContain("S3");
    expect(managerText("S3 rejects new PUT ACLs that grant public access to buckets or objects.", "zh"))
      .toContain("S3");
  });

  it("localizes the managed personal access identity and key labels", () => {
    expect(managerText("Managed personal access identity", "fr")).toBe("Identité d’accès personnel gérée");
    expect(managerText("Managed personal access identity", "de")).toBe("Verwaltete persönliche Zugriffsidentität");
    expect(managerText("Managed personal access identity", "zh")).toBe("托管的个人访问身份");
    expect(managerText("Managed personal access key", "fr")).toBe("Clé d’accès personnel gérée");
    expect(managerText("Managed personal access key", "de")).toBe("Verwalteter persönlicher Zugriffsschlüssel");
    expect(managerText("Managed personal access key", "zh")).toBe("托管的个人访问密钥");
  });

  it("falls back to English when Manager copy is missing", () => {
    expect(managerText("Unknown Manager copy", "fr")).toBe("Unknown Manager copy");
    expect(managerText("Unknown Manager copy", "de")).toBe("Unknown Manager copy");
    expect(managerText("Unknown Manager copy", "zh")).toBe("Unknown Manager copy");
  });

});
