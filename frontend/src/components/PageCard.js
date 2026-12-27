import React from 'react';
import Card from 'react-bootstrap/Card';


// A page of text on the same index card as the landlord and property pages.
export function PageCard({ title, children }) {
  return (
    <Card className="page-card font-typewriter">
      <Card.Body>
        <h1 className="title-row text-center font-handwritten">{title}</h1>
        <div className="ruled">{children}</div>
      </Card.Body>
    </Card>
  );
}

// One question or topic on the card.
export function CardSection({ title, children }) {
  return (
    <section>
      <h2 className="font-handwritten">{title}</h2>
      {children}
    </section>
  );
}
