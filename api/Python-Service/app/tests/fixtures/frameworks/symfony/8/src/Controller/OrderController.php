<?php

namespace App\Controller;

use Symfony\Bundle\FrameworkBundle\Controller\AbstractController;
use Symfony\Component\HttpFoundation\Response;
use Symfony\Component\Routing\Attribute\Route;

#[Route('/orders')]
final class OrderController extends AbstractController
{
    // Unguarded GET (warning).
    #[Route('', name: 'order_index', methods: ['GET'])]
    public function index(): Response
    {
        return $this->render('order/index.html.twig');
    }

    // Unguarded POST (error).
    #[Route('', name: 'order_create', methods: ['POST'])]
    public function create(): Response
    {
        return $this->redirectToRoute('order_index');
    }

    // Guarded by a call in the action.
    #[Route('/{id}', name: 'order_delete', methods: ['DELETE'])]
    public function delete(int $id): Response
    {
        $this->denyAccessUnlessGranted('ROLE_ADMIN');

        return $this->redirectToRoute('order_index');
    }
}
