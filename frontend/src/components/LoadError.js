import React from 'react';
import { PageCard } from './PageCard';


export default function LoadError() {
  return (
    <PageCard title="This page didn’t load">
      <p>Please try again in a minute.</p>
    </PageCard>
  );
}
