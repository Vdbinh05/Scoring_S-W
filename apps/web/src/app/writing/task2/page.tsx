'use client';

import React from 'react';
import { WritingDesk } from '@/components/WritingDesk';

export default function WritingTask2Page() {
  return (
    <div data-testid="writing-task2-page">
      <WritingDesk fixedTask="task2" />
    </div>
  );
}
