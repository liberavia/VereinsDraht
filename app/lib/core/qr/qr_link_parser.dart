import 'package:flutter/foundation.dart';

/// Base type for QR payloads recognized by the VereinsDraht app.
@immutable
sealed class ParsedQrPayload {
  const ParsedQrPayload();
}

/// Personal onboarding invitation QR (`https://<domain>/join?server=...&token=...`).
final class PersonalInviteQr extends ParsedQrPayload {
  const PersonalInviteQr({
    required this.serverBaseUrl,
    required this.inviteToken,
  });

  final String serverBaseUrl;
  final String inviteToken;
}

/// Reusable division self-join QR (`https://<domain>/join?server=...&code=...`).
final class DivisionJoinQr extends ParsedQrPayload {
  const DivisionJoinQr({
    required this.serverBaseUrl,
    required this.joinCode,
  });

  final String serverBaseUrl;
  final String joinCode;
}

/// Admin web-interface QR login challenge (`vereinsdraht://qr-login?token=...`).
final class AdminQrLoginPayload extends ParsedQrPayload {
  const AdminQrLoginPayload({required this.qrToken});

  final String qrToken;
}

/// Exception thrown when a scanned or pasted QR string cannot be parsed safely.
class QrParseException implements Exception {
  const QrParseException(this.message);

  final String message;

  @override
  String toString() => message;
}

/// Parses VereinsDraht QR codes (personal invite, division self-join, admin QR login).
class QrLinkParser {
  const QrLinkParser._();

  static ParsedQrPayload parse(String rawInput) {
    final trimmed = rawInput.trim();
    if (trimmed.isEmpty) {
      throw const QrParseException('Bitte einen QR-Code scannen oder einen Link einfügen.');
    }

    final uri = Uri.tryParse(trimmed);
    if (uri == null || !uri.hasScheme) {
      throw const QrParseException('Ungültiges Link-Format.');
    }

    final scheme = uri.scheme.toLowerCase();
    if (scheme == 'vereinsdraht' && uri.host.toLowerCase() == 'qr-login') {
      final token = uri.queryParameters['token']?.trim() ?? '';
      if (token.isEmpty) {
        throw const QrParseException('QR-Login-Link enthält kein gültiges Token.');
      }
      return AdminQrLoginPayload(qrToken: token);
    }

    if (scheme != 'https' && scheme != 'http') {
      throw const QrParseException('Es werden nur https://- oder vereinsdraht://-Links unterstützt.');
    }

    final serverBaseUrl = _resolveServerBaseUrl(uri);
    final token = uri.queryParameters['token']?.trim() ?? '';
    final code = uri.queryParameters['code']?.trim() ?? '';

    if (token.isNotEmpty) {
      return PersonalInviteQr(serverBaseUrl: serverBaseUrl, inviteToken: token);
    }
    if (code.isNotEmpty) {
      return DivisionJoinQr(serverBaseUrl: serverBaseUrl, joinCode: code);
    }

    throw const QrParseException(
      'Der Link enthält weder ein persönliches Einladungs-Token noch einen Abteilungs-Code.',
    );
  }

  static String _resolveServerBaseUrl(Uri uri) {
    final serverParam = uri.queryParameters['server']?.trim();
    if (serverParam != null && serverParam.isNotEmpty) {
      if (serverParam.startsWith('http://') || serverParam.startsWith('https://')) {
        final parsed = Uri.tryParse(serverParam);
        if (parsed != null && parsed.hasAuthority) {
          return '${parsed.scheme}://${parsed.authority}';
        }
      }
      final inferredScheme = uri.scheme.toLowerCase();
      return '$inferredScheme://$serverParam';
    }
    if (!uri.hasAuthority) {
      throw const QrParseException('Keine gültige Vereins-Server-Adresse gefunden.');
    }
    return '${uri.scheme}://${uri.authority}';
  }
}
