import 'package:supabase_flutter/supabase_flutter.dart';

import '../../../core/errors/failure.dart';
import '../../../core/network/api_client.dart';
import '../../../core/network/api_endpoints.dart';
import '../domain/app_user.dart';

/// Auth is split across two systems by design (see architecture doc):
///  - Supabase Auth owns credentials (sign-in/sign-out, session/JWT issuance)
///  - FastAPI owns the app-domain profile (role, permissions, active status)
///
/// This repository is the single place that talks to both.
class AuthRepository {
  AuthRepository(this._apiClient);

  final ApiClient _apiClient;
  final SupabaseClient _supabase = Supabase.instance.client;

  Future<void> signInWithPassword({required String email, required String password}) async {
    try {
      final response = await _supabase.auth.signInWithPassword(email: email, password: password);
      if (response.session == null) {
        throw const Failure(code: 'LOGIN_FAILED', message: 'Login failed. Please try again.');
      }
    } on AuthException catch (e) {
      throw Failure(code: 'LOGIN_FAILED', message: e.message);
    }
    // Make sure this account has an app profile (idempotent). Accounts that
    // signed up themselves get a 'pending' profile until an admin gives them
    // a role; admin-created accounts already have one.
    await _ensureProfile();
  }

  Future<void> _ensureProfile({String? fullName}) async {
    try {
      await _apiClient.post<Map<String, dynamic>>('/auth/register-profile', data: {if (fullName != null) 'full_name': fullName});
    } catch (_) {
      // Non-fatal: /auth/me below reports the real problem if there still is no profile.
    }
  }

  /// Self sign-up. The new account has no access until an admin assigns a
  /// role (the first account ever created becomes the admin).
  Future<void> signUp({required String fullName, required String email, required String password}) async {
    try {
      final response = await _supabase.auth.signUp(email: email, password: password, data: {'full_name': fullName});
      if (response.session == null) {
        throw const Failure(
          code: 'CONFIRM_EMAIL',
          message: 'Account created. Check your email to confirm it, then sign in. An admin will then give you access.',
        );
      }
    } on AuthException catch (e) {
      throw Failure(code: 'SIGNUP_FAILED', message: e.message);
    }
    await _ensureProfile(fullName: fullName);
  }

  /// Sends the "choose a new password" e-mail.
  Future<void> sendPasswordReset(String email) async {
    try {
      await _supabase.auth.resetPasswordForEmail(email);
    } on AuthException catch (e) {
      throw Failure(code: 'RESET_FAILED', message: e.message);
    }
  }

  /// Change the signed-in user's own password (re-checks the current one first).
  Future<void> changePassword({required String currentPassword, required String newPassword}) async {
    final email = _supabase.auth.currentUser?.email;
    if (email == null) throw Failure.unauthorized();
    try {
      await _supabase.auth.signInWithPassword(email: email, password: currentPassword);
    } on AuthException {
      throw const Failure(code: 'WRONG_PASSWORD', message: 'Your current password is not correct.');
    }
    try {
      await _supabase.auth.updateUser(UserAttributes(password: newPassword));
    } on AuthException catch (e) {
      throw Failure(code: 'PASSWORD_FAILED', message: e.message);
    }
  }

  Future<void> signOut() async {
    await _supabase.auth.signOut();
  }

  bool get isLoggedIn => _supabase.auth.currentSession != null;

  Stream<AuthState> get authStateChanges => _supabase.auth.onAuthStateChange;

  /// Fetches the caller's app-domain profile (role + permissions) from
  /// FastAPI. Called right after login, and whenever the app needs to
  /// refresh the user's permission set (e.g. after an admin changes their role).
  Future<AppUser> fetchCurrentUser() async {
    final response = await _apiClient.get<Map<String, dynamic>>(ApiEndpoints.me);
    return AppUser.fromJson(response.data!);
  }
}
