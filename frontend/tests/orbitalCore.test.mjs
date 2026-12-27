import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const jsx = fs.readFileSync(path.resolve('frontend/src/components/OrbitalCore.jsx'), 'utf8');
const css = fs.readFileSync(path.resolve('frontend/src/components/OrbitalCore.css'), 'utf8');

test('OrbitalCore implements all required real application states', () => {
    for (const st of ['idle', 'offline', 'wake', 'listening', 'processing', 'responding', 'vision', 'executing', 'approval', 'error']) {
        assert.match(css, new RegExp(`data-state="${st}"`), `Missing CSS rules for state "${st}"`);
    }
});

test('OrbitalCore CSS enforces aspect ratio, visibility pause, and reduced motion', () => {
    assert.match(css, /aspect-ratio:\s*1\s*\/\s*1/);
    assert.match(css, /flex-shrink:\s*0/);
    assert.match(css, /\.oc-paused/);
    assert.match(css, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
});

test('OrbitalCore JSX subscribes to visibilitychange and guards audio amplitude', () => {
    assert.match(jsx, /visibilitychange/);
    assert.match(jsx, /Number\.isFinite\(audioLevel\)/);
    assert.match(jsx, /awaiting_approval/);
});
