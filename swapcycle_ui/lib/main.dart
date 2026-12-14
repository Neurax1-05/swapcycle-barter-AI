import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/material.dart';
import 'match_result_screen.dart';
import 'auth_gate.dart';
import 'available_items_screen.dart';
import 'firebase_options.dart';
import 'profile_screen.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  await Firebase.initializeApp(
    options: DefaultFirebaseOptions.currentPlatform,
  );

  runApp(const SwapCycleApp());
}

class SwapCycleApp extends StatelessWidget {
  const SwapCycleApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'SwapCycle',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(
          seedColor: Colors.teal,
        ),
        useMaterial3: true,
      ),
      home: const AuthGate(),
    );
  }
}

// ============================================================
// LISTING MODEL
// ============================================================

class Listing {
  final String id;
  final String owner;
  final String item;
  final String category;
  final String brand;
  final String condition;

  /// Value range in RM (see fairness.dart); null until suggested or set.
  final double? valueMin;
  final double? valueMax;
  final String valueSource; // 'ai' | 'user' | ''

  const Listing({
    required this.id,
    required this.owner,
    required this.item,
    required this.category,
    required this.brand,
    required this.condition,
    this.valueMin,
    this.valueMax,
    this.valueSource = '',
  });

  Map<String, dynamic> valueMap() => {
        'valueMin': valueMin,
        'valueMax': valueMax,
      };

  factory Listing.fromFirestore(
    DocumentSnapshot<Map<String, dynamic>> doc,
  ) {
    final data = doc.data()!;

    return Listing(
      id: doc.id,
      owner: data['ownerId'] as String? ?? '',
      item: data['item'] as String? ?? '',
      category: data['category'] as String? ?? '',
      brand: data['brand'] as String? ?? '',
      condition: data['condition'] as String? ?? '',
      valueMin: (data['valueMin'] as num?)?.toDouble(),
      valueMax: (data['valueMax'] as num?)?.toDouble(),
      valueSource: data['valueSource'] as String? ?? '',
    );
  }
}

// ============================================================
// MAIN MENU
// ============================================================

class ListingFeedScreen extends StatelessWidget {
  const ListingFeedScreen({super.key});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('SwapCycle'),
        centerTitle: true,
        actions: [
          // MY PROFILE
          IconButton(
            icon: const Icon(Icons.person),
            tooltip: 'My Profile',
            onPressed: () {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (context) => const ProfileScreen(),
                ),
              );
            },
          ),

          // MY MATCHES
          IconButton(
            icon: const Icon(Icons.sync_alt),
            tooltip: 'My Matches',
            onPressed: () {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (context) =>
                      const MatchResultScreen(),
                ),
              );
            },
          ),

          // LOGOUT
          IconButton(
            icon: const Icon(Icons.logout),
            tooltip: 'Sign out',
            onPressed: () {
              FirebaseAuth.instance.signOut();
            },
          ),
        ],
      ),

      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Icon(
                Icons.swap_horiz,
                size: 90,
              ),

              const SizedBox(height: 20),

              const Text(
                'Welcome to SwapCycle',
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 28,
                  fontWeight: FontWeight.bold,
                ),
              ),

              const SizedBox(height: 8),

              const Text(
                'What would you like to do?',
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 16,
                  color: Colors.grey,
                ),
              ),

              const SizedBox(height: 40),

              // ==================================================
              // I WANT SOMETHING
              // ==================================================

              SizedBox(
                height: 65,
                child: ElevatedButton.icon(
                  icon: const Icon(
                    Icons.search,
                    size: 28,
                  ),
                  label: const Text(
                    'I Want Something',
                    style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  onPressed: () {
                    Navigator.push(
                      context,
                      MaterialPageRoute(
                        builder: (context) =>
                            const PreferenceInputScreen(),
                      ),
                    );
                  },
                ),
              ),

              const SizedBox(height: 16),

              // ==================================================
              // MAKE A LISTING
              // ==================================================

              SizedBox(
                height: 65,
                child: ElevatedButton.icon(
                  icon: const Icon(
                    Icons.add_box_outlined,
                    size: 28,
                  ),
                  label: const Text(
                    'Make a Listing',
                    style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  onPressed: () {
                    Navigator.push(
                      context,
                      MaterialPageRoute(
                        builder: (context) =>
                            const AddListingScreen(),
                      ),
                    );
                  },
                ),
              ),

              const SizedBox(height: 16),

              // ==================================================
              // BROWSE AVAILABLE ITEMS
              // ==================================================

              SizedBox(
                height: 65,
                child: ElevatedButton.icon(
                  icon: const Icon(
                    Icons.grid_view,
                    size: 28,
                  ),
                  label: const Text(
                    'Browse Available Items',
                    style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  onPressed: () {
                    Navigator.push(
                      context,
                      MaterialPageRoute(
                        builder: (context) =>
                            const AvailableItemsScreen(),
                      ),
                    );
                  },
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

// ============================================================
// I WANT / PREFERENCE PAGE
// ============================================================

class PreferenceInputScreen extends StatefulWidget {
  const PreferenceInputScreen({super.key});

  @override
  State<PreferenceInputScreen> createState() =>
      _PreferenceInputScreenState();
}

class _PreferenceInputScreenState
    extends State<PreferenceInputScreen> {
  final TextEditingController _controller =
      TextEditingController();

  bool _submitting = false;
  String? _submittedText;
  String? _error;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _submitPreference() async {
    final text = _controller.text.trim();

    if (text.isEmpty) return;

    setState(() {
      _submitting = true;
      _error = null;
    });

    try {
      final user =
          FirebaseAuth.instance.currentUser;

      if (user == null) {
        throw Exception('You are not logged in.');
      }

      await FirebaseFirestore.instance
          .collection('preferences')
          .add({
        'userId': user.uid,
        'rawText': text,
        'submittedAt':
            FieldValue.serverTimestamp(),
        'status': 'pending',
      });

      setState(() {
        _submittedText = text;
        _controller.clear();
      });
    } catch (e) {
      setState(() {
        _error = 'Failed to submit: $e';
      });
    } finally {
      if (mounted) {
        setState(() {
          _submitting = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text(
          'What are you looking for?',
        ),
      ),

      body: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment:
              CrossAxisAlignment.stretch,
          children: [
            const Text(
              'Describe what you want in your own words. '
              'This gets normalized by SwapCycle\'s AI before matching.',
              style: TextStyle(
                color: Colors.grey,
              ),
            ),

            const SizedBox(height: 16),

            TextField(
              controller: _controller,
              maxLines: 4,
              decoration: const InputDecoration(
                border: OutlineInputBorder(),
                hintText:
                    'e.g. I want a beginner-friendly Yamaha guitar, '
                    'good condition is fine.',
              ),
            ),

            const SizedBox(height: 12),

            ElevatedButton(
              onPressed: _submitting
                  ? null
                  : _submitPreference,
              child: _submitting
                  ? const SizedBox(
                      height: 18,
                      width: 18,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                      ),
                    )
                  : const Text(
                      'Submit Preference',
                    ),
            ),

            if (_error != null) ...[
              const SizedBox(height: 12),

              Text(
                _error!,
                style: const TextStyle(
                  color: Colors.red,
                ),
              ),
            ],

            if (_submittedText != null) ...[
              const SizedBox(height: 24),

              const Text(
                'Preference saved:',
                style: TextStyle(
                  fontWeight: FontWeight.bold,
                ),
              ),

              const SizedBox(height: 8),

              Card(
                color: Theme.of(context)
                    .colorScheme
                    .surfaceContainerHighest,
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Text(
                    _submittedText!,
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

// ============================================================
// MAKE A LISTING PAGE
// ============================================================

class AddListingScreen extends StatefulWidget {
  const AddListingScreen({super.key});

  @override
  State<AddListingScreen> createState() =>
      _AddListingScreenState();
}

class _AddListingScreenState
    extends State<AddListingScreen> {
  final _formKey =
      GlobalKey<FormState>();

  final _itemController =
      TextEditingController();

  final _brandController =
      TextEditingController();

  String _category = 'guitar';
  String _condition = 'good';

  // Optional: the owner's own value range in RM. Left empty, the backend
  // suggests one. Filled in, it always wins (valueSource 'user').
  final _valueMinController = TextEditingController();
  final _valueMaxController = TextEditingController();

  bool _submitting = false;
  String? _error;
  bool _submitted = false;

  static const _categories = [
    'guitar',
    'camera',
    'bicycle',
    'book',
    'electronics',
    'clothing',
    'other',
  ];

  static const _conditions = [
    'new',
    'like new',
    'good',
    'fair',
    'poor',
  ];

  @override
  void dispose() {
    _itemController.dispose();
    _brandController.dispose();
    _valueMinController.dispose();
    _valueMaxController.dispose();
    super.dispose();
  }

  Future<void> _submitListing() async {
    if (!_formKey.currentState!.validate()) {
      return;
    }

    setState(() {
      _submitting = true;
      _error = null;
      _submitted = false;
    });

    try {
      final user =
          FirebaseAuth.instance.currentUser;

      if (user == null) {
        throw Exception(
          'You are not logged in.',
        );
      }

      final minText = _valueMinController.text.trim();
      final maxText = _valueMaxController.text.trim();
      final vMin = double.tryParse(minText);
      final vMax = double.tryParse(maxText);
      final hasValue = minText.isNotEmpty || maxText.isNotEmpty;
      if (hasValue &&
          (vMin == null || vMax == null || vMin < 0 || vMax < vMin)) {
        throw Exception(
          'Value range: enter both numbers, with the second at least '
          'as large as the first (or leave both empty).',
        );
      }

      await FirebaseFirestore.instance
          .collection('listings')
          .add({
        'ownerId': user.uid,
        'item': _itemController.text.trim(),
        'category': _category,
        'brand': _brandController.text.trim(),
        'condition': _condition,
        'status': 'active',
        if (hasValue) ...{
          'valueMin': vMin,
          'valueMax': vMax,
          'valueSource': 'user',
        },
        'createdAt':
            FieldValue.serverTimestamp(),
      });

      setState(() {
        _submitted = true;
        _itemController.clear();
        _brandController.clear();
        _valueMinController.clear();
        _valueMaxController.clear();
      });
    } catch (e) {
      setState(() {
        _error =
            'Failed to add listing: $e';
      });
    } finally {
      if (mounted) {
        setState(() {
          _submitting = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text(
          'Make a Listing',
        ),
      ),

      body: Padding(
        padding: const EdgeInsets.all(16),
        child: Form(
          key: _formKey,
          child: ListView(
            children: [
              const Text(
                'List something you own that you\'d be willing to swap.',
                style: TextStyle(
                  color: Colors.grey,
                ),
              ),

              const SizedBox(height: 16),

              // ITEM
              TextFormField(
                controller: _itemController,
                decoration:
                    const InputDecoration(
                  border:
                      OutlineInputBorder(),
                  labelText: 'Item name',
                  hintText:
                      'e.g. Acoustic Guitar',
                ),
                validator: (value) {
                  if (value == null ||
                      value.trim().isEmpty) {
                    return 'Required';
                  }

                  return null;
                },
              ),

              const SizedBox(height: 12),

              // CATEGORY
              DropdownButtonFormField<String>(
                initialValue: _category,
                decoration:
                    const InputDecoration(
                  border:
                      OutlineInputBorder(),
                  labelText: 'Category',
                ),
                items: _categories
                    .map(
                      (category) =>
                          DropdownMenuItem(
                        value: category,
                        child: Text(category),
                      ),
                    )
                    .toList(),
                onChanged: (value) {
                  if (value == null) return;

                  setState(() {
                    _category = value;
                  });
                },
              ),

              const SizedBox(height: 12),

              // BRAND
              TextFormField(
                controller:
                    _brandController,
                decoration:
                    const InputDecoration(
                  border:
                      OutlineInputBorder(),
                  labelText: 'Brand',
                  hintText:
                      'e.g. Yamaha',
                ),
                validator: (value) {
                  if (value == null ||
                      value.trim().isEmpty) {
                    return 'Required';
                  }

                  return null;
                },
              ),

              const SizedBox(height: 12),

              // CONDITION
              DropdownButtonFormField<String>(
                initialValue: _condition,
                decoration:
                    const InputDecoration(
                  border:
                      OutlineInputBorder(),
                  labelText: 'Condition',
                ),
                items: _conditions
                    .map(
                      (condition) =>
                          DropdownMenuItem(
                        value: condition,
                        child: Text(condition),
                      ),
                    )
                    .toList(),
                onChanged: (value) {
                  if (value == null) return;

                  setState(() {
                    _condition = value;
                  });
                },
              ),

              const SizedBox(height: 12),

              // OPTIONAL VALUE RANGE (RM). Empty = suggested for you.
              Row(
                children: [
                  Expanded(
                    child: TextFormField(
                      controller: _valueMinController,
                      keyboardType: const TextInputType.numberWithOptions(
                        decimal: true,
                      ),
                      decoration: const InputDecoration(
                        border: OutlineInputBorder(),
                        labelText: 'Value from (RM)',
                        hintText: 'optional',
                      ),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: TextFormField(
                      controller: _valueMaxController,
                      keyboardType: const TextInputType.numberWithOptions(
                        decimal: true,
                      ),
                      decoration: const InputDecoration(
                        border: OutlineInputBorder(),
                        labelText: 'to (RM)',
                        hintText: 'optional',
                      ),
                    ),
                  ),
                ],
              ),
              const Padding(
                padding: EdgeInsets.only(top: 4),
                child: Text(
                  'Leave empty and we suggest a range; what you enter always '
                  'wins. It is used to show how even a swap is.',
                  style: TextStyle(color: Colors.grey, fontSize: 12),
                ),
              ),

              const SizedBox(height: 20),

              // SUBMIT
              ElevatedButton(
                onPressed: _submitting
                    ? null
                    : _submitListing,
                child: _submitting
                    ? const SizedBox(
                        height: 18,
                        width: 18,
                        child:
                            CircularProgressIndicator(
                          strokeWidth: 2,
                        ),
                      )
                    : const Text(
                        'Add Listing',
                      ),
              ),

              if (_error != null) ...[
                const SizedBox(height: 12),

                Text(
                  _error!,
                  style:
                      const TextStyle(
                    color: Colors.red,
                  ),
                ),
              ],

              if (_submitted) ...[
                const SizedBox(height: 12),

                const Text(
                  'Listing added successfully!',
                  style: TextStyle(
                    color: Colors.green,
                    fontWeight:
                        FontWeight.bold,
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}