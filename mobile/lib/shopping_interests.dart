import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'shopping_rankings.dart';

typedef SavedProduct = ({ShoppingStore store, String name});

class ShoppingInterests extends ChangeNotifier {
  static final shared = ShoppingInterests();
  static const channel = MethodChannel('pobi/shopping');
  static const maxKeywords = 8;
  static const maxKeywordLength = 32;
  static const maxProducts = 40;
  static const _maxNameLength = 240;

  List<SavedProduct> _products = const [];
  List<String> _keywords = const [];
  List<SavedProduct> get products => _products;
  List<String> get keywords => _keywords;
  bool ready = false;
  bool readFailed = false;
  bool saving = false;
  bool _reading = false;
  bool get editable => ready && !saving;

  Future<void> read() async {
    if (ready || _reading) return;
    _reading = true;
    try {
      final raw = await channel
          .invokeMethod<String>('readShoppingInterests')
          .timeout(const Duration(seconds: 3));
      if (raw != null) {
        final data = jsonDecode(raw);
        if (data is! Map ||
            data['version'] != 1 ||
            data['products'] is! List ||
            data['keywords'] is! List) {
          throw const FormatException('Unknown shopping preferences');
        }
        final products = <SavedProduct>{};
        for (final item in data['products']) {
          if (item is! Map ||
              item['store'] is! String ||
              !_validText(item['name'], _maxNameLength)) {
            throw const FormatException('Invalid saved product');
          }
          final store = ShoppingStore.values
              .where((s) => s.name == item['store'])
              .firstOrNull;
          if (store == null) throw const FormatException('Unknown store');
          products.add((store: store, name: item['name'] as String));
        }
        final words = <String>[];
        for (final word in data['keywords']) {
          if (!_validText(word, maxKeywordLength)) {
            throw const FormatException('Invalid keyword');
          }
          if (!words.any((w) => w.toLowerCase() == word.toLowerCase())) {
            words.add(word as String);
          }
        }
        if (products.length > maxProducts || words.length > maxKeywords) {
          throw const FormatException('Unsupported preferences size');
        }
        _products = List.unmodifiable(products);
        _keywords = List.unmodifiable(words);
      }
      ready = true;
      readFailed = false;
    } on Exception {
      readFailed = true;
    } finally {
      _reading = false;
      notifyListeners();
    }
  }

  static bool _validText(Object? value, int limit) =>
      value is String && value.trim().isNotEmpty && value.length <= limit;

  Future<bool> addKeyword(String input) async {
    final word = input.trim();
    if (!editable || !_validText(word, maxKeywordLength)) return false;
    if (_keywords.any((w) => w.toLowerCase() == word.toLowerCase())) {
      return true;
    }
    if (_keywords.length == maxKeywords) return false;
    return _write(_products, [..._keywords, word]);
  }

  Future<bool> removeKeyword(String word) =>
      _write(_products, _keywords.where((w) => w != word).toList());

  Future<bool> toggle(SavedProduct product) async {
    if (!editable || !_validText(product.name, _maxNameLength)) return false;
    final items = [..._products];
    if (!items.remove(product)) {
      if (items.length == maxProducts) return false;
      items.insert(0, product);
    }
    return _write(items, _keywords);
  }

  Future<bool> _write(List<SavedProduct> items, List<String> words) async {
    if (!editable) return false;
    saving = true;
    notifyListeners();
    try {
      final data = jsonEncode({
        'version': 1,
        'products': [
          for (final p in items) {'store': p.store.name, 'name': p.name},
        ],
        'keywords': words,
      });
      await channel.invokeMethod<void>('writeShoppingInterests', data);
      _products = List.unmodifiable(items);
      _keywords = List.unmodifiable(words);
      return true;
    } on Exception {
      return false;
    } finally {
      saving = false;
      notifyListeners();
    }
  }
}
