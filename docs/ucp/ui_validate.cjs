// Structural validator used by ui_reference.py. Ajv 6.12.6 (Draft-07).
// No remote schema loading and no mutation/coercion of the input document.
const fs = require('fs');
const path = require('path');
const Ajv = require('ajv');
const schema = JSON.parse(fs.readFileSync(path.join(__dirname, 'ui.schema.json'), 'utf8'));
const validate = new Ajv({allErrors: false, jsonPointers: true}).compile(schema);
try {
  const document = JSON.parse(fs.readFileSync(0, 'utf8'));
  if (!validate(document)) {
    process.stderr.write(JSON.stringify(validate.errors) + '\n');
    process.exitCode = 1;
  }
} catch (error) {
  process.stderr.write(error.message + '\n');
  process.exitCode = 1;
}
