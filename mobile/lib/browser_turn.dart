part of 'desk.dart';

extension BrowserTurn on Desk {
  /// Opens a site in the Mac Chrome.
  ///
  /// [onWait] and [isCancelled] are for servers that make the app wait for a
  /// shared Chrome; this server runs the request at once.
  Future<Json> openWebSession(
    Json body, {
    void Function(int position)? onWait,
    bool Function()? isCancelled,
    Duration pollEvery = const Duration(seconds: 2),
  }) {
    _requireChatPair();
    return _authCall('POST', 'web-session/open', body);
  }
}
