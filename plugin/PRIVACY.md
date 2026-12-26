# Colab Runner: privacy

Colab Runner is a Batiyao AI plugin that runs Python on your own Google Colab computers. It is not
made by Google or by Batiyao.

**What it sends, and where**

- **Your Google key** goes only to `oauth2.googleapis.com`, Google's sign-in service, which answers
  with a sign-in that lasts about an hour. The key can use Google Colab as you. It asks for no other
  access to your Google account.
- **The code you run, and that short sign-in,** go only to `colaboratory.googleapis.com`, Google's
  Colab service. The code itself can reach whatever you write it to reach.

Google's own [privacy policy](https://policies.google.com/privacy) applies to both.

**What it keeps on your phone**

- Your key, in the phone's secure storage.
- Your last 10 runs: the first line of the code, the status and up to 3,000 characters of output.
  The full code is kept only until the run ends.

The results are given to Batiyao AI, so that it can answer you. The plugin has no server of its own,
collects no statistics and sends nothing to its author.

**To remove everything:** remove the plugin in Batiyao, then remove the app's access at
[myaccount.google.com/connections](https://myaccount.google.com/connections).
